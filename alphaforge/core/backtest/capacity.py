"""容量曲线（Round 5：直面做策略反馈的"残酷性/容量"）。

策略反馈：1% 的人赚 99% 的超额；一个因子的净 alpha 会随投入资金增大、被市场冲击成本侵蚀。
本模块用日均成交额(ADV) + 平方根冲击成本模型，算选中因子组合的【净 alpha / 净 Sharpe 随投入资金(AUM)衰减】，
定位净收益走坏到阈值的容量近似区间。这是 R4"拥挤诊断"(换手 + 覆盖度启发式)的数据支持版补充。

诚实边界（评审硬约束）：
- daily 全市场成交额是分钟级真实执行流动性的【乐观上界】（无分钟级 ADV，DATA_GAP）；单票参与度封顶不线性外推。
- 冲击系数 c 为文献经验区间假设（约 0.3~1.0），非本数据拟合（无真实订单簿/冲击校准，DATA_GAP）。
- 报【区间/曲线族】不报单点精确容量；这是对本段历史净收益的容量近似诊断，非对未来容量的预测。
- ADV/σ 用 trailing 窗并 shift(1) 保 PIT；只在 research 段评估（调用方保证，不读 holdout）。

口径说明（migration.html §07）：本 core 模块只保留市场无关、可离线单测的纯函数 ``capacity_curve``，
它只消费调用方传入的 weights / daily / liquidity 字典。原 A 股 ``trailing_liquidity``
依赖数据源加载（``mfa.data.sources``），属上层 providers 职责，按铁律不进 core。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from alphaforge.core.backtest.cost import CostModel
from alphaforge.core.backtest.metrics import _f


def capacity_curve(
    weights: list[dict],
    daily: list[dict],
    liquidity: dict,
    cost: CostModel,
    *,
    segment: str,
    impact_coefs: list[float],
    aum_grid: list[float],
    max_participation: float = 0.10,
    can_cross: bool = True,
) -> dict:
    """按投入资金(AUM)网格算容量曲线族（每个冲击系数 c 一条）。

    weights：build_portfolio(return_weights=True) 的逐 (trade_date, symbol, w)。
    daily：build_portfolio 的逐日（含 net_realized / carry / gross_return）。
    liquidity：trailing_liquidity 产物（adv/vol，已 PIT）。

    口径：从既有 net_realized 出发，加回其内含的 flat 滑点（flat_slippage·(1−carry) 或 ·1），
    再减去随 AUM 变化的平方根冲击成本，避免双重计成本。AUM→0 时冲击→0，退化为只含佣金+印花的净收益。
    impact_cost_t(AUM) = Σ_i |Δw_i,t| · c·σ_i·sqrt(min(AUM·|Δw_i|/ADV_i, max_participation))。
    """
    adv_map, vol_map = liquidity.get("adv", {}), liquidity.get("vol", {})
    by_date_w: dict[str, dict] = {}
    for r in weights:
        by_date_w.setdefault(r["trade_date"], {})[r["symbol"]] = float(r["w"])
    daily_by_date = {r["trade_date"]: r for r in daily}
    dates = sorted(by_date_w.keys())
    flat_slip = cost.flat_slippage

    # 各日 Δw（与前一持仓比），并预存每名 participation 的"单位 AUM 分母"= |Δw|/ADV
    day_trades: list[dict] = []
    prev: dict[str, float] = {}
    for d in dates:
        cur = by_date_w[d]
        names = set(cur) | set(prev)
        dw = {s: abs(cur.get(s, 0.0) - prev.get(s, 0.0)) for s in names}
        dr = daily_by_date.get(d, {})
        carry = float(dr.get("carry", 0.0) or 0.0)
        net_real = dr.get("net_realized")
        # 加回 net_realized 内含的 flat 滑点（与 build_portfolio 的 carry/cross 口径一致）
        slip_charged = flat_slip * (1.0 - carry) if can_cross else flat_slip
        day_trades.append({"date": d, "dw": dw, "net_realized": net_real, "slip_charged": slip_charged})
        prev = cur

    n_days = sum(1 for t in day_trades if t["net_realized"] is not None)
    if n_days < 5:
        return {"segment": segment, "available": False, "reason": "research 段交易日不足", "n_days": n_days}

    curves = []
    for c in impact_coefs:
        pts = []
        for aum in aum_grid:
            net_series = []
            tot_part, part_cap_hits, miss = 0.0, 0, 0
            n_part = 0
            for t in day_trades:
                nr = t["net_realized"]
                if nr is None:
                    continue
                impact = 0.0
                for s, dw in t["dw"].items():
                    if dw <= 0:
                        continue
                    adv = adv_map.get((s, t["date"]))
                    sigma = vol_map.get((s, t["date"]))
                    if adv is None or sigma is None:
                        miss += 1
                        continue
                    part = (aum * dw) / adv
                    n_part += 1
                    tot_part += part
                    if part > max_participation:
                        part_cap_hits += 1
                    part = min(part, max_participation)        # 单票参与度封顶，不线性外推
                    impact += dw * CostModel.impact_bps(part, sigma, c)
                net_series.append(float(nr) + t["slip_charged"] - impact)
            ser = pd.Series(net_series, dtype=float)         # 避免与循环内 symbol 变量 s 同名（评审 nit）
            std = ser.std(ddof=1)
            sharpe = (ser.mean() / std * np.sqrt(252)) if std and not np.isnan(std) else np.nan
            pts.append({
                "aum": aum, "net_mean": _f(ser.mean()), "net_sharpe": _f(sharpe),
                "avg_participation": _f(tot_part / n_part) if n_part else None,
                "cap_hit_ratio": _f(part_cap_hits / n_part) if n_part else None,
            })
        curves.append({"impact_coef": c, "points": pts})

    # 无冲击基准 Sharpe（AUM→0，impact=0，所有 c 共用）：容量定义为相对此基准的衰减（评审 nit#6）。
    base_ret = pd.Series([t["net_realized"] + t["slip_charged"] for t in day_trades if t["net_realized"] is not None], dtype=float)
    bstd = base_ret.std(ddof=1)
    baseline_sharpe = _f((base_ret.mean() / bstd * np.sqrt(252)) if bstd and not np.isnan(bstd) else np.nan)

    # 容量上限近似：净 Sharpe 跌到【无冲击基准】一半 的 AUM。网格内未折半 → 容量 ≥ 网格上界（censored，
    # 不与 base≤0 不适用混为 None 丢弃；最乐观的低 c 曲线最易 off-grid，否则上界被系统性低估，评审 minor#4/#5/#7）。
    grid_max = max(aum_grid)
    limits = []
    for cv in curves:
        lim, censored = None, False
        if baseline_sharpe is not None and baseline_sharpe > 0:
            for p in cv["points"]:
                if p["net_sharpe"] is not None and p["net_sharpe"] < 0.5 * baseline_sharpe:
                    lim = p["aum"]
                    break
            if lim is None:                       # 网格内始终 ≥ 半基准：容量超网格上界
                lim, censored = grid_max, True
        limits.append({"impact_coef": cv["impact_coef"], "capacity_aum_half_sharpe": lim,
                       "censored": censored, "baseline_sharpe": baseline_sharpe})
    applicable = [x["capacity_aum_half_sharpe"] for x in limits if x["capacity_aum_half_sharpe"] is not None]
    if applicable:
        capacity_range = [min(applicable), max(applicable)]
        # 上界对应最乐观(低 c)曲线；若它 off-grid 则上界为"≥网格上界"
        range_censored = bool(any(x["censored"] and x["capacity_aum_half_sharpe"] == max(applicable) for x in limits))
        undefined_reason = None
    else:
        capacity_range, range_censored = None, False
        undefined_reason = "base_sharpe_nonpositive"   # 无冲击基准 Sharpe ≤0，不定义容量（≠超网格）

    miss_ratio = None
    total_legs = sum(len([1 for s, dw in t["dw"].items() if dw > 0]) for t in day_trades)
    if total_legs:
        miss_ratio = round(sum(
            1 for t in day_trades for s, dw in t["dw"].items()
            if dw > 0 and ((s, t["date"]) not in adv_map or (s, t["date"]) not in vol_map)) / total_legs, 4)

    return {
        "segment": segment, "available": True, "n_days": n_days,
        "impact_coefs": impact_coefs, "aum_grid": aum_grid, "max_participation": max_participation,
        "baseline_sharpe": baseline_sharpe,
        "curves": curves, "capacity_limits": limits, "capacity_aum_range": capacity_range,
        "capacity_range_censored": range_censored,           # 上界为"≥网格上界"（最乐观曲线 off-grid）
        "capacity_undefined_reason": undefined_reason,        # None / "base_sharpe_nonpositive"
        "grid_max": grid_max, "adv_vol_missing_ratio": miss_ratio,
        "note": ("容量为基于假设冲击系数(DATA_GAP)、全市场 ADV 乐观上界(DATA_GAP)的本段历史近似诊断，"
                 "相对无冲击基准 Sharpe 折半定义、报区间非单点，非对未来容量的预测；"
                 "冲击替换 net_realized 的 flat 滑点不双重计成本；网格内未折半记为容量≥网格上界(censored)。"),
    }
