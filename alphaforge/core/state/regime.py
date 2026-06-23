"""市场状态库（技术规格 §6）。

由全市场分钟横截面聚合得到低维状态：趋势、波动、流动性、宽度、拥挤、时段。
本期：regime（波动/趋势）与 time-of-day 进入调权，其余作诊断（§6 纠偏③）。
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def daily_market_state(panel: pd.DataFrame, vol_window: int = 5) -> pd.DataFrame:
    """逐交易日的市场状态表。"""
    last = panel.sort_values(["symbol", "trade_date", "minute_index"]).groupby(["symbol", "trade_date"]).tail(1)
    last = last.sort_values(["symbol", "trade_date"])
    last["day_ret"] = last.groupby("symbol", sort=False)["close_adj"].pct_change()

    g = last.groupby("trade_date")
    state = pd.DataFrame({
        "market_ret": g["day_ret"].mean(),
        "breadth_up": g["day_ret"].apply(lambda s: float((s > 0).mean())),
        "dispersion": g["day_ret"].std(),            # 拥挤/分化代理
        "total_amount": g["amount"].sum() if "amount" in last else np.nan,
    }).reset_index()
    state = state.sort_values("trade_date")
    state["realized_vol"] = state["market_ret"].rolling(vol_window, min_periods=2).std()
    state["liquidity_z"] = _zscore(np.log(state["total_amount"].replace(0, np.nan)))
    state["trend_z"] = _zscore(state["market_ret"].rolling(vol_window, min_periods=2).mean())

    vol_med = state["realized_vol"].median()
    state["vol_regime"] = np.where(state["realized_vol"] >= vol_med, "high_vol", "low_vol")
    state["trend_regime"] = np.select(
        [state["trend_z"] > 0.5, state["trend_z"] < -0.5], ["up", "down"], default="range"
    )
    return state


def regime_conditioned_ic(ic_timeseries_records: list[dict], state: pd.DataFrame, regime_col: str = "vol_regime") -> dict:
    """把单组合 IC 时序按 regime 分组求均值（验证分状态结构性差异，§6 验收）。"""
    if not ic_timeseries_records:
        return {}
    ic = pd.DataFrame(ic_timeseries_records)
    if ic.empty or "trade_date" not in ic:
        return {}
    merged = ic.merge(state[["trade_date", regime_col]], on="trade_date", how="left")
    out = {}
    for reg, grp in merged.groupby(regime_col):
        out[str(reg)] = {
            "rank_ic_mean": float(grp["rank_ic"].mean()) if grp["rank_ic"].notna().any() else None,
            "n": int(grp["rank_ic"].notna().sum()),
        }
    return out


def regime_fragility(cond_ic: dict, min_n: int = 10) -> dict:
    """由 regime_conditioned_ic 的分状态 IC 给"时点依赖性"诊断（Round 4）。

    做策略反馈的"择时"：横截面因子若只在单一市场状态有效，其收益依赖踩中那个状态，
    与"靠选股能力赚真 alpha"不同。本函数读各 regime 的 rank_ic_mean 与样本数 n：
    - n < min_n 的 regime 标 insufficient（小样本不足以判脆弱，不臆断），不参与变号判定；
    - 足量 regime 间 IC 变号，或最弱足量 regime |IC| 过低 → fragile_flag=True。
    输出连续值（最弱 regime IC、是否变号）而非仅二元标签。这是历史时点依赖性诊断，非对未来的预测。
    """
    cond_ic = cond_ic or {}
    valid, insufficient = {}, []
    for reg, v in cond_ic.items():
        ic = (v or {}).get("rank_ic_mean")
        nn = (v or {}).get("n")
        if ic is not None and nn is not None and nn >= min_n:
            valid[str(reg)] = float(ic)
        else:
            insufficient.append(str(reg))
    if len(valid) < 2:
        return {"fragile_flag": None, "reason": "insufficient_regimes",
                "valid_regimes": list(valid.keys()), "insufficient_regimes": insufficient,
                "note": "足量样本的市场状态不足 2 个，无法判定时点依赖性（不臆断）。"}
    worst_regime = min(valid, key=lambda k: abs(valid[k]))
    worst_ic = valid[worst_regime]
    signs = {1 if x > 1e-4 else (-1 if x < -1e-4 else 0) for x in valid.values()}
    sign_flips = len({s for s in signs if s != 0}) > 1
    fragile = bool(sign_flips or abs(worst_ic) < 0.01)
    if sign_flips:
        detail = f"IC 在足量市场状态间变号（{', '.join(f'{k}:{valid[k]:.4f}' for k in valid)}），时点依赖性强。"
    elif fragile:
        detail = f"最弱状态 {worst_regime} 的 |IC| {abs(worst_ic):.4f} 偏低（<0.01），部分状态下近乎失效。"
    else:
        detail = "各足量市场状态下 IC 同号且均不弱，时点依赖性较低。"
    return {"fragile_flag": fragile, "sign_flips": sign_flips,
            "worst_regime": worst_regime, "worst_regime_ic": round(worst_ic, 5),
            "regime_ic": {k: round(v, 5) for k, v in valid.items()},
            "valid_regimes": list(valid.keys()), "insufficient_regimes": insufficient,
            "detail": detail, "note": "历史时点依赖性诊断，非对未来市场状态的预测。"}


def _zscore(s: pd.Series) -> pd.Series:
    std = s.std()
    return (s - s.mean()) / std if std and not np.isnan(std) else s * 0.0
