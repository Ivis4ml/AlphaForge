"""单票日内分析原语（ReAct 量化智能体的工具底座）。

与全市场截面、次日收益的主流程不同，这里聚焦【单只股票、日内、N 个 bar 前向收益】，
对应"短周期动量/反转 + 可回测/可解释/可风控的日内策略草案"。所有因子仅用 trailing 信息，
前向收益与回测的交易决策都在 bar 收盘时基于已知信息做出，无未来函数。

15 分钟网格每日 16 bar；horizon 以 bar 计（1/2/4 bar），按 resolution 标注分钟数。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from alphaforge.core.utils import safe_div

# 候选日内因子（名称 -> (人类可读描述, 经济直觉)）
FACTOR_DEFS = {
    "mom_1b": ("近 1 bar 收益（短动量）", "短周期价格惯性"),
    "mom_4b": ("近 4 bar 收益（中动量）", "稍长窗口的趋势延续"),
    "volume_spike": ("成交量 / 过去 8 bar 均量", "放量异动，常伴随信息冲击"),
    "vwap_gap": ("收盘相对当日 VWAP 偏离", "偏离日内均价，存在均值回归引力"),
    "range_4b": ("过去 4 bar 平均振幅", "波动放大期，趋势更易延续或反转"),
    "big_vol_reversal": ("放量上冲后的反向信号", "放量冲高后短期获利回吐/均值回归"),
}


def bars_to_minutes(h: int, resolution: str) -> str:
    step = 15 if resolution == "15min" else 1
    return f"{h * step}min"


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """排序、编号、计算日内 PIT VWAP 与全部候选因子（trailing）。"""
    df = df.sort_values(["trade_date", "minute"]).reset_index(drop=True).copy()
    g = df.groupby("trade_date", sort=False)
    df["bar"] = g.cumcount()
    df["cum_amt"] = g["amount"].cumsum()
    df["cum_vol"] = g["volume"].cumsum()
    df["vwap"] = safe_div(df["cum_amt"], df["cum_vol"])

    df["mom_1b"] = g["close"].pct_change(1)
    df["mom_4b"] = g["close"].pct_change(4)
    # 过去 8 bar 均量（trailing，排除当前 bar）
    df["vol_ma8"] = g["volume"].transform(lambda s: s.rolling(8, min_periods=2).mean().shift(1))
    df["volume_spike"] = safe_div(df["volume"], df["vol_ma8"])
    df["vwap_gap"] = safe_div(df["close"], df["vwap"]) - 1
    hl = safe_div(df["high"] - df["low"], df["close"])
    df["range_4b"] = hl.groupby(df["trade_date"], sort=False).transform(
        lambda s: s.rolling(4, min_periods=2).mean().shift(1))
    df["big_vol_reversal"] = -df["mom_1b"] * (df["volume_spike"].clip(lower=1) - 1)
    return df


def forward_returns(df: pd.DataFrame, horizons: list[int]) -> pd.DataFrame:
    """逐 bar 的 h 个 bar 前向收益（仅当日内，跨日为 NaN）。"""
    g = df.groupby("trade_date", sort=False)["close"]
    for h in horizons:
        df[f"fwd_{h}"] = g.shift(-h) / df["close"] - 1
    return df


def audit(df: pd.DataFrame) -> dict:
    """数据审计：字段、规模、缺失、放量尖峰、时段覆盖、涨跌停临近。"""
    n = int(len(df))
    if n == 0:
        return {"ok": False, "note": "无该股该区间分钟数据。"}
    days = sorted(df["trade_date"].unique())
    minutes = sorted(df["minute"].unique())
    # 缺失：以 (天数 × 每日应有 bar 数) 为基准
    per_day = df.groupby("trade_date").size()
    grid = int(per_day.max())
    missing_rate = float(1 - n / (len(days) * grid)) if grid else 0.0
    # 放量尖峰：volume_spike > 4
    spike = int((df.get("volume_spike", pd.Series(dtype=float)) > 4).sum())
    # 异常成交量（用于 winsorize 提示）：超过 99.5 分位
    vq = df["volume"].quantile(0.995)
    extreme_vol = int((df["volume"] > vq).sum())
    return {
        "ok": True,
        "fields": ["datetime", "open", "high", "low", "close", "volume", "amount"],
        "n_bars": n, "n_days": len(days), "bars_per_day": grid,
        "date_range": [days[0], days[-1]],
        "session": [minutes[0], minutes[-1]] if minutes else None,
        "missing_rate": round(missing_rate, 4),
        "volume_spike_bars": spike,
        "extreme_volume_bars": extreme_vol,
        "notes": [
            f"缺失率约 {missing_rate*100:.2f}%（按 {len(days)}天×{grid}bar 基准）。",
            f"放量尖峰（量比>4）{spike} 个 bar，建议 winsorize。",
            "日内首尾 bar 流动性与定价噪声较大，可考虑剔除开盘首 bar 与收盘末 bar。",
        ],
    }


def test_factors(df: pd.DataFrame, factors: list[str], horizons: list[int], resolution: str,
                 q: float = 0.2) -> list[dict]:
    """逐因子 × 逐 horizon 计算 RankIC 与 top-bottom 前向收益差。"""
    out = []
    for f in factors:
        if f not in df.columns:
            continue
        for h in horizons:
            sub = df[[f, f"fwd_{h}"]].replace([np.inf, -np.inf], np.nan).dropna()
            if len(sub) < 50 or sub[f].nunique() < 5:
                continue
            ic = stats.spearmanr(sub[f], sub[f"fwd_{h}"]).correlation
            hi = sub[sub[f] >= sub[f].quantile(1 - q)][f"fwd_{h}"].mean()
            lo = sub[sub[f] <= sub[f].quantile(q)][f"fwd_{h}"].mean()
            out.append({
                "factor": f, "horizon_bars": h, "horizon": bars_to_minutes(h, resolution),
                "ic": None if ic is None or np.isnan(ic) else round(float(ic), 4),
                "top_minus_bottom": None if np.isnan(hi - lo) else round(float(hi - lo), 6),
                "n": int(len(sub)),
            })
    return out


def pick_best(tests: list[dict]) -> dict | None:
    """按 |IC| 选最强的 (因子, horizon)。"""
    valid = [t for t in tests if t.get("ic") is not None]
    if not valid:
        return None
    return max(valid, key=lambda t: abs(t["ic"]))


def draft_strategy(best: dict, df: pd.DataFrame) -> dict:
    """据最强因子构造日内规则草案：方向（动量/反转）、入场阈值、持有、止损。"""
    f, h = best["factor"], best["horizon_bars"]
    ic = best["ic"]
    direction = "momentum" if ic >= 0 else "reversal"
    z = (df[f] - df[f].mean()) / (df[f].std(ddof=0) or 1.0)
    thr = 1.0  # |z|>1 视为极端信号
    desc, mech = FACTOR_DEFS.get(f, (f, ""))
    rules = {
        "signal_factor": f, "factor_desc": desc, "mechanism": mech,
        "direction": direction, "horizon_bars": h, "horizon": best["horizon"],
        "entry": f"标准化 {f} 的 |z| > {thr}（极端{'放大' if direction=='momentum' else '偏离'}）",
        "side_rule": ("z>0 顺势做多、z<0 顺势做空" if direction == "momentum"
                      else "z>0 反向做空、z<0 反向做多"),
        "hold": f"持有 {h} 个 bar（{best['horizon']}）后平仓",
        "stop": "反向偏离入场价 0.4% 止损",
        "filters": ["剔除每日首 bar 与末 bar", "放量尖峰 winsorize"],
        "z_threshold": thr,
    }
    return rules


def backtest(df: pd.DataFrame, rules: dict, fees: list[float] | None = None) -> dict:
    """日内非重叠回测：信号触发入场，持有 h bar 平仓；含手续费压力测试。"""
    fees = fees if fees is not None else [0.0001, 0.0003, 0.0005]
    f, h = rules["signal_factor"], rules["horizon_bars"]
    direction = rules["direction"]
    thr = rules.get("z_threshold", 1.0)
    # 标准化改为【expanding + shift(1)】的 point-in-time 口径：只用过去信息定阈值，去除入场端的样本内泄漏（顾问 I-4）。
    s = df[f].astype("float64")
    mu = s.expanding(min_periods=20).mean().shift(1)
    sd = s.expanding(min_periods=20).std(ddof=0).shift(1)
    z = (s - mu) / sd.where(sd > 0)
    df = df.assign(_z=z)

    trades: list[float] = []
    per_day_counts: dict[str, int] = {}
    for date, gd in df.groupby("trade_date", sort=True):
        gd = gd.reset_index(drop=True)
        n = len(gd)
        i = 1  # 跳过首 bar
        while i < n - 1:
            zval = gd.loc[i, "_z"]
            if pd.notna(zval) and abs(zval) > thr:
                exit_i = min(i + h, n - 1)
                if exit_i <= i:
                    break
                raw = gd.loc[exit_i, "close"] / gd.loc[i, "close"] - 1
                side = np.sign(zval) if direction == "momentum" else -np.sign(zval)
                trades.append(float(side * raw))
                per_day_counts[date] = per_day_counts.get(date, 0) + 1
                i = exit_i + 1  # 非重叠
            else:
                i += 1

    n_trades = len(trades)
    if n_trades == 0:
        return {"n_trades": 0, "note": "样本期内无信号触发。"}
    arr = np.array(trades)
    n_days = max(1, df["trade_date"].nunique())
    # 净值与最大回撤（按交易序列）
    equity = np.cumprod(1 + arr)
    peak = np.maximum.accumulate(equity)
    max_dd = float((equity / peak - 1).min())
    base = {
        "n_trades": n_trades,
        "trades_per_day": round(n_trades / n_days, 2),
        "gross_mean_return": round(float(arr.mean()), 6),
        "win_rate": round(float((arr > 0).mean()), 4),
        "max_drawdown": round(max_dd, 4),
        "cum_return": round(float(equity[-1] - 1), 4),
        "turnover_note": "每笔双边换手；频率高",
        "standardization": "expanding_pit",
        "selection_caveat": "入场阈值用 expanding(PIT)；但因子与方向仍由全样本 IC 选定，属样本内，"
                            "win_rate/cum_return 不应外推为样本外业绩（完整 walk-forward 为后续项）。",
    }
    # 手续费压力（双边）
    fee_test = []
    for fee in fees:
        net = arr - 2 * fee
        fee_test.append({
            "fee": fee, "fee_bps": round(fee * 1e4, 1),
            "net_mean_return": round(float(net.mean()), 6),
            "tradable": bool(net.mean() > 0),
        })
    base["fee_stress"] = fee_test
    # 收益是否集中在少数日（前 3 高收益日占比）
    by_day = {}
    idx = 0
    for date, c in per_day_counts.items():
        by_day[date] = float(arr[idx:idx + c].sum()); idx += c
    tot = sum(v for v in by_day.values() if v > 0) or 1.0
    top3 = sum(sorted([v for v in by_day.values() if v > 0], reverse=True)[:3])
    base["top3_day_profit_share"] = round(top3 / tot, 3)
    base["daily_pnl"] = [{"trade_date": d, "pnl": round(v, 5)} for d, v in sorted(by_day.items())]
    return base


def cross_section_agg(rows: list[dict], ref_sign: int, factor: str, horizon: str) -> dict:
    """汇总样本股票池上的复算结果，给出横截面稳健性判断。

    rows: 每只股票的 {symbol, ic, n_trades, win_rate, gross_mean_return, fee3_tradable}。
    ref_sign: 单票最优因子 IC 的符号（方向先验）；统计多少股票与之同向。
    """
    valid = [r for r in rows if r.get("ic") is not None]
    n = len(valid)
    if n == 0:
        return {"available": False, "note": "样本股票池无足够数据。", "stocks": []}
    ics = [r["ic"] for r in valid]
    same = sum(1 for x in ics if (x >= 0) == (ref_sign >= 0))
    tradable = sum(1 for r in valid if r.get("fee3_tradable"))
    wins = [r["win_rate"] for r in valid if r.get("win_rate") is not None]
    mean_ic = float(np.mean(ics))
    robust = bool(same / n >= 0.6 and abs(mean_ic) >= 0.02 and ((mean_ic >= 0) == (ref_sign >= 0)))
    return {
        "available": True, "factor": factor, "horizon": horizon, "n_stocks": n,
        "mean_ic": round(mean_ic, 4), "median_ic": round(float(np.median(ics)), 4),
        "ic_dispersion": round(float(np.std(ics)), 4),
        "pct_same_sign": round(same / n, 3), "pct_fee_tradable": round(tradable / n, 3),
        "mean_win_rate": round(float(np.mean(wins)), 4) if wins else None,
        "robust": robust,
        "stocks": sorted(valid, key=lambda r: -(abs(r.get("ic") or 0))),
    }


def single_factor_ic(df: pd.DataFrame, factor: str, h: int, resolution: str) -> float | None:
    """单股单因子在某 horizon 的 RankIC（横截面验证逐股复算用）。"""
    res = test_factors(df, [factor], [h], resolution)
    return res[0]["ic"] if res else None


def assess_risk(bt: dict, audit_res: dict) -> dict:
    """据回测与审计给出风控判断。"""
    flags = []
    fee03 = next((x for x in bt.get("fee_stress", []) if abs(x["fee"] - 0.0003) < 1e-9), None)
    fee_sensitive = not (fee03 and fee03["tradable"])
    if fee_sensitive:
        flags.append("对手续费高度敏感：3bp 双边后期望收益转负或接近零。")
    if bt.get("top3_day_profit_share", 0) > 0.6:
        flags.append("收益集中在少数交易日，稳定性存疑（前 3 日贡献>60%）。")
    if (bt.get("max_drawdown") or 0) < -0.1:
        flags.append(f"最大回撤较深（{bt.get('max_drawdown')}）。")
    flags.append("单票样本，缺乏横截面稳健性，需扩展到股票池验证。")
    flags.append("未计入滑点与盘口流动性；涨跌停日需单独处理。")
    return {"fee_sensitive": fee_sensitive, "flags": flags}
