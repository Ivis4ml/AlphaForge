"""组合构建：score→权重 + 换手惩罚（M-4，取代分位等权篮子）。

动机（顾问 I-1 + leader）：
- 旧口径把 top 分位内的票【等权】平均，且按 turnover=1.0 一刀切扣成本，等于假设每天 100%
  资金做一次完整往返，与因子的信号持续性无关，对低换手因子不公平。
- M-4 给出三件事：
  1. score→权重：在 top 分位内按 等权 / rank 线性 / score 比例 赋权，得到真正的"组合"
     而非简单篮子；权重 long-only 且和为 1。
  2. 实际换手：用相邻交易日的权重变化算单边换手 turnover_t = 0.5·Σ|w_t − w_{t-1}|，
     据此扣成本，奖励信号持续（持仓稳定）的因子。
  3. 两套成本口径并列、均标注为【假设】（避免成本假设本身变成过拟合通道）：
     - net_flat：每个持仓一次完整往返，cost = roundtrip（旧口径，最保守）；
     - net_realized：买点==卖点时，连续两期都持有的票可在同一时刻把"卖旧+买新"内部交叉，
       省去这部分往返，cost_t = roundtrip·(1 − carry_t)；买点≠卖点无法交叉，退化为 flat。

卖出严格 conditioned on 买入：只有买点【可买】(buy_ok) 且因子有值的票进入候选与赋权；
涨停封板的票不进组合也无卖出；卖点跌停按 sell_postpone 顺延，仍不可成交记 unfilled（权重作废、归一到可成交票）。

结算锚点泛化（migration.html §07）：A 股隐式 T+1 的 ``next_map`` 被外置为可注入的
``sell_date_map``（买入交易日 -> 卖出交易日），默认回落到 ``next_day_map`` 以保 A 股口径不变；
卖点分钟可由 ``sell_minute`` 覆盖（美股盘中/收盘退出），缺省沿用 ``sell_time``（A 股次日同点）。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from alphaforge.core.backtest.cost import DEFAULT_COST, CostModel
from alphaforge.core.backtest.combos import _sell_postpone_price
from alphaforge.core.backtest.metrics import _f, max_drawdown, portfolio_summary
from alphaforge.core.settlement import next_day_map

WEIGHT_SCHEMES = ("equal", "rank", "score")


def score_weights(score: pd.Series, scheme: str = "rank") -> pd.Series:
    """把一组（已选入组合的）票的 score 转成 long-only、和为 1 的权重。

    - equal：等权（与旧篮子一致，作基线）。
    - rank：组内按 score 升序排名做线性权重（最高分权重最大），对极端值稳健。
    - score：按 score 相对组内最小值的正部分比例赋权（保留强弱差异）。
    退化（全相等 / 非有限）时回落等权。
    """
    s = pd.to_numeric(score, errors="coerce")
    n = len(s)
    if n == 0:
        return s
    if scheme == "equal" or s.nunique(dropna=True) <= 1:
        return pd.Series(1.0 / n, index=s.index)
    if scheme == "rank":
        r = s.rank(method="first")          # 1..n，最高分 rank 最大 → 权重最大
        return r / r.sum()
    if scheme == "score":
        pos = (s - s.min()).clip(lower=0)
        tot = pos.sum()
        return pos / tot if tot > 0 else pd.Series(1.0 / n, index=s.index)
    raise ValueError(f"未知权重方案: {scheme}")


def name_level_fwd(panel: pd.DataFrame, buy_time: str, sell_time: str,
                   sell_postpone: bool = True,
                   sell_date_map: dict[str, str] | None = None,
                   sell_minute: str | None = None) -> pd.DataFrame:
    """逐 (trade_date, symbol) 的【候选无关】次日前向价：买入价 / 买点可买 / 有效卖出价。

    只依赖价格与 buy_ok/sell_ok/postpone，与 factor_col、direction 无关，故可在同一面板上对
    多候选组合预计算一次复用（性能优化）。与 _name_level_frame 的前向部分逐元素同口径。

    sell_date_map：买入交易日 -> 卖出交易日的结算锚点映射。None 时回落到 ``next_day_map``
        （A 股 T+1 次日映射），保数值口径不变。
    sell_minute：卖点分钟覆盖。None 时沿用 ``sell_time``（A 股次日同点）。
    """
    panel = panel.sort_values(["symbol", "trade_date", "minute_index"]).copy()
    panel["_sell_fill"] = _sell_postpone_price(panel)
    if sell_date_map is None:
        sell_date_map = next_day_map(sorted(panel["trade_date"].unique()))
    buy = panel.loc[panel["minute"].eq(buy_time), ["trade_date", "symbol", "close_adj", "buy_ok"]].copy()
    buy = buy.rename(columns={"close_adj": "buy_close_adj"})
    buy["sell_date"] = buy["trade_date"].map(sell_date_map)
    buy = buy[buy["sell_date"].notna()]
    sell = panel.loc[panel["minute"].eq(sell_minute or sell_time)].rename(
        columns={"trade_date": "sell_date", "close_adj": "sell_close_at_t",
                 "sell_ok": "sell_ok_t", "_sell_fill": "sell_fill_t"}
    )[["sell_date", "symbol", "sell_close_at_t", "sell_ok_t", "sell_fill_t"]]
    m = buy.merge(sell, on=["sell_date", "symbol"], how="left")
    sell_ok_b = m["sell_ok_t"].fillna(False).astype(bool)
    postponed = m["sell_fill_t"] if sell_postpone else np.nan
    m["sell_eff"] = np.where(sell_ok_b, m["sell_close_at_t"], postponed)
    return m[["trade_date", "symbol", "buy_close_adj", "buy_ok", "sell_eff"]]


def _name_level_frame(panel: pd.DataFrame, factor_col: str, buy_time: str, sell_time: str,
                      direction: int, sell_postpone: bool, fwd_nl: pd.DataFrame | None = None,
                      sell_date_map: dict[str, str] | None = None,
                      sell_minute: str | None = None) -> pd.DataFrame:
    """逐 (trade_date, symbol) 的 score / 次日前向收益 / 可买标记（与 36 组合同口径）。

    fwd_nl：可选的【候选无关前向价帧】（name_level_fwd 产物）。提供时跳过前向价/可成交的重算，
    仅算与 factor_col/direction 相关的 score/eligible/ret，前向价复用 fwd_nl。数值逐元素一致。

    sell_date_map / sell_minute：结算锚点注入（见 name_level_fwd）。仅在自算前向价（fwd_nl=None）
    时生效；复用 fwd_nl 时由 fwd_nl 的生成方决定，本函数不再重算前向价。
    """
    if fwd_nl is None:
        panel = panel.sort_values(["symbol", "trade_date", "minute_index"]).copy()
        panel["_sell_fill"] = _sell_postpone_price(panel)
        if sell_date_map is None:
            sell_date_map = next_day_map(sorted(panel["trade_date"].unique()))

        buy = panel.loc[panel["minute"].eq(buy_time), ["trade_date", "symbol", factor_col, "close_adj", "buy_ok"]].copy()
        buy = buy.rename(columns={"close_adj": "buy_close_adj"})
        buy["sell_date"] = buy["trade_date"].map(sell_date_map)
        buy = buy[buy["sell_date"].notna()]
        buy["score"] = buy[factor_col] * direction
        buy["eligible"] = buy["buy_ok"].fillna(False).astype(bool) & buy[factor_col].notna()
        elig = buy[buy["eligible"]].copy()

        sell = panel.loc[panel["minute"].eq(sell_minute or sell_time)].rename(
            columns={"trade_date": "sell_date", "close_adj": "sell_close_at_t",
                     "sell_ok": "sell_ok_t", "_sell_fill": "sell_fill_t"}
        )[["sell_date", "symbol", "sell_close_at_t", "sell_ok_t", "sell_fill_t"]]
        m = elig.merge(sell, on=["sell_date", "symbol"], how="left")
        sell_ok_b = m["sell_ok_t"].fillna(False).astype(bool)
        postponed = m["sell_fill_t"] if sell_postpone else np.nan
        m["sell_eff"] = np.where(sell_ok_b, m["sell_close_at_t"], postponed)
        m["ret"] = m["sell_eff"] / m["buy_close_adj"] - 1
        return m[["trade_date", "symbol", "score", "ret"]]

    # 复用预计算前向：只算 factor 相关部分；fwd_nl 仅含有 sell_date 的买点行，故 eligible∩fwd_nl 与原口径一致
    buy = panel.loc[panel["minute"].eq(buy_time), ["trade_date", "symbol", factor_col, "buy_ok"]].copy()
    buy["score"] = buy[factor_col] * direction
    buy["eligible"] = buy["buy_ok"].fillna(False).astype(bool) & buy[factor_col].notna()
    elig = buy[buy["eligible"]][["trade_date", "symbol", "score"]]
    m = elig.merge(fwd_nl[["trade_date", "symbol", "buy_close_adj", "sell_eff"]], on=["trade_date", "symbol"], how="left")
    m["ret"] = m["sell_eff"] / m["buy_close_adj"] - 1
    return m[["trade_date", "symbol", "score", "ret"]]


def build_portfolio(
    panel: pd.DataFrame,
    factor_col: str,
    buy_time: str,
    sell_time: str,
    top_quantile: float = 0.10,
    direction: int = 1,
    scheme: str = "rank",
    sell_postpone: bool = True,
    cost: CostModel | None = None,
    fwd_nl: pd.DataFrame | None = None,
    return_weights: bool = False,
    sell_date_map: dict[str, str] | None = None,
    sell_minute: str | None = None,
) -> dict:
    """构建按 score 赋权的组合，计算毛/净（flat & realized）日收益与实际换手。

    返回 summary（毛 + 两套净）、daily（逐日收益与换手）、turnover 统计、组合集中度。
    fwd_nl：可选的候选无关前向价帧（name_level_fwd 产物），同一面板上多候选复用以省重算，不改数值。
    return_weights：为真时额外返回 weights（list[{trade_date, symbol, w}]，已归一），供容量模型复用同一次回测
    的逐票权重（Round 5；默认 False 不改 daily 形状、不动既有调用者）。
    sell_date_map / sell_minute：结算锚点注入（见 name_level_fwd）。None 时回落到 A 股 T+1 次日同点，
    保数值口径不变；美股 T+0 由调用方传 same_day_map + 收盘 sell_minute。
    """
    if scheme not in WEIGHT_SCHEMES:
        raise ValueError(f"未知权重方案: {scheme}")
    cost = cost or DEFAULT_COST
    rc = cost.roundtrip
    can_cross = buy_time == sell_time   # 买点==卖点时，连续持有可在同一时刻交叉，省往返
    df = _name_level_frame(panel, factor_col, buy_time, sell_time, direction, sell_postpone, fwd_nl=fwd_nl,
                           sell_date_map=sell_date_map, sell_minute=sell_minute)

    daily_rows: list[dict] = []
    weight_rows: list[dict] = []   # return_weights：逐 (trade_date, symbol, w) 已归一权重，供容量模型复用
    prev_w: dict[str, float] = {}
    # 单次 groupby 分区代替逐日 df[df.trade_date.eq(d)] 全表布尔扫描（sort=True 按日期升序，与 sorted(unique)
    # 同序、组内行序保持，逐日序贯依赖 prev_w 不变）→ 字节级等价、更快。
    for d, g in df.groupby("trade_date", sort=True):
        elig = g[g["score"].notna()]
        if elig.empty:
            continue
        k = max(1, int(np.ceil(len(elig) * top_quantile)))
        picked = elig.nlargest(k, "score").copy()
        w = score_weights(picked["score"], scheme)
        picked = picked.assign(w=w.to_numpy())
        # 仅在可成交（ret 有值）票上结算，权重重新归一，未成交权重作废
        tradable = picked[picked["ret"].notna()].copy()
        if tradable.empty:
            continue
        tradable["w"] = tradable["w"] / tradable["w"].sum()
        gross = float((tradable["w"] * tradable["ret"]).sum())

        cur_w = dict(zip(tradable["symbol"], tradable["w"]))
        if return_weights:
            weight_rows.extend({"trade_date": d, "symbol": s, "w": float(w)} for s, w in cur_w.items())
        names = set(cur_w) | set(prev_w)
        one_way_turnover = 0.5 * sum(abs(cur_w.get(s, 0.0) - prev_w.get(s, 0.0)) for s in names)
        carry = sum(min(cur_w.get(s, 0.0), prev_w.get(s, 0.0)) for s in names)  # 可交叉的重叠仓位
        cost_realized = rc * (1.0 - carry) if can_cross else rc
        # 集中度：有效持仓数 = 1/HHI
        hhi = float((tradable["w"] ** 2).sum())
        daily_rows.append({
            "trade_date": d, "n_holdings": int(len(tradable)),
            "gross_return": _f(gross),
            "net_flat": _f(gross - rc),
            "net_realized": _f(gross - cost_realized),
            "turnover": round(float(one_way_turnover), 4),
            "carry": round(float(carry), 4),
            "eff_holdings": round(1.0 / hhi, 2) if hhi > 0 else None,
        })
        prev_w = cur_w

    if not daily_rows:
        out0 = {"factor": factor_col, "scheme": scheme, "n_days": 0, "summary": None,
                "daily": [], "note": "无可成交交易日"}
        if return_weights:
            out0["weights"] = []
        return out0

    dd = pd.DataFrame(daily_rows)
    gross_s = pd.Series([r["gross_return"] for r in daily_rows])
    flat_s = pd.Series([r["net_flat"] for r in daily_rows])
    real_s = pd.Series([r["net_realized"] for r in daily_rows])
    summary = {
        "gross": portfolio_summary(gross_s),
        "net_flat": portfolio_summary(flat_s),
        "net_realized": portfolio_summary(real_s),
        "net_realized_max_drawdown": max_drawdown(real_s),
        "mean_turnover": round(float(dd["turnover"].mean()), 4),
        "mean_carry": round(float(dd["carry"].mean()), 4),
        "mean_eff_holdings": round(float(dd["eff_holdings"].dropna().mean()), 2) if dd["eff_holdings"].notna().any() else None,
    }
    out = {
        "factor": factor_col, "scheme": scheme,
        "buy_time": buy_time, "sell_time": sell_time, "top_quantile": top_quantile,
        "direction": int(direction), "n_days": len(daily_rows),
        "cost": cost.as_dict(), "cross_avoids_roundtrip": bool(can_cross),
        "summary": summary, "daily": daily_rows,
        "cost_caveat": ("成本为假设：net_flat 设每个持仓一次完整往返；net_realized 在买点==卖点时，"
                        "连续持有的重叠仓位按同一时刻交叉省去往返。两者并列以便敏感性核对。"),
    }
    if return_weights:
        out["weights"] = weight_rows
    return out


def portfolio_compare(
    panel: pd.DataFrame,
    factor_col: str,
    buy_time: str,
    sell_time: str,
    top_quantile: float = 0.10,
    direction: int = 1,
    sell_postpone: bool = True,
    cost: CostModel | None = None,
    sell_date_map: dict[str, str] | None = None,
    sell_minute: str | None = None,
) -> dict:
    """等权篮子 vs rank 加权 vs score 加权 的并列对比（M-4 主产物）。

    等权 + flat 成本即旧口径，作为基线；rank/score 展示赋权与换手惩罚后的净收益变化。
    sell_date_map / sell_minute：结算锚点注入，透传给 build_portfolio（None 时回落 A 股 T+1）。
    """
    schemes = {}
    for sch in WEIGHT_SCHEMES:
        schemes[sch] = build_portfolio(panel, factor_col, buy_time, sell_time, top_quantile,
                                       direction, sch, sell_postpone, cost,
                                       sell_date_map=sell_date_map, sell_minute=sell_minute)
    rows = []
    for sch, r in schemes.items():
        s = r.get("summary") or {}
        rows.append({
            "scheme": sch,
            "gross_mean": (s.get("gross") or {}).get("mean_return"),
            "net_flat_mean": (s.get("net_flat") or {}).get("mean_return"),
            "net_realized_mean": (s.get("net_realized") or {}).get("mean_return"),
            "net_realized_sharpe": (s.get("net_realized") or {}).get("sharpe"),
            "mean_turnover": s.get("mean_turnover"),
            "mean_eff_holdings": s.get("mean_eff_holdings"),
        })
    return {
        "factor": factor_col, "buy_time": buy_time, "sell_time": sell_time,
        "top_quantile": top_quantile, "direction": int(direction),
        "comparison": rows, "by_scheme": schemes,
        "baseline_note": "scheme=equal + net_flat 等同旧分位等权篮子口径；rank/score 为 M-4 新增赋权方案。",
    }
