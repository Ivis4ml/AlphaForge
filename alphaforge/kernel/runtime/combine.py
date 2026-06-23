"""多因子组合与边际贡献（汇报执行方案 实验三；技术规格 §5⑧ 残差因子）。

- combine_equal_z：等权标准化合成。
- residual_increment：新因子对已有因子集的残差增量 IC（独立贡献）。
- evaluate_factor_ic：用代表性买卖组合快速评估单因子 IC（供搜寻 loop 打分）。

口径单一来源：``_forward_ret_frame`` / ``_ic_from_fwd`` / ``evaluate_factor_ic`` 复用
``core.governance.sealed`` 的同名实现（封闭协议与搜寻打分共用同一前向收益与 RankIC 口径），
本模块只在其上补充组合合成（combine_equal_z）、IC 衰减（multi_horizon_ic）、残差增量（residual_increment）。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from alphaforge.core.backtest.metrics import ic_series, ic_summary
from alphaforge.core.factors.normalize import standardize_cross_section
from alphaforge.core.governance.sealed import (
    _forward_ret_frame,
    _ic_from_fwd,
    evaluate_factor_ic,
)

__all__ = [
    "combine_equal_z",
    "evaluate_factor_ic",
    "multi_horizon_ic",
    "residual_increment",
    "_forward_ret_frame",
    "_ic_from_fwd",
]


def combine_equal_z(panel: pd.DataFrame, factor_cols: list[str], directions: dict[str, int] | None = None) -> pd.Series:
    """等权合成：各因子方向归一后标准化求均值。"""
    directions = directions or {}
    parts = []
    for c in factor_cols:
        z = standardize_cross_section(panel, c) * directions.get(c, 1)
        parts.append(z)
    if not parts:
        return pd.Series(np.nan, index=panel.index)
    return pd.concat(parts, axis=1).mean(axis=1)


def multi_horizon_ic(panel: pd.DataFrame, factor_col: str, buy_time: str) -> dict:
    """同一因子在多个前向 horizon 上的 RankIC（IC 衰减曲线，M-1）。

    horizon：+1bar（15min）/ +4bar（约 1h）/ EOD（当日收盘）/ next_day（次日同点，原口径）。
    日内 horizon 用 (symbol,trade_date) 组内 shift，跨日为 NaN，杜绝隔日未来函数。
    """
    p = panel.sort_values(["symbol", "trade_date", "minute_index"])
    gc = p.groupby(["symbol", "trade_date"], sort=False)["close_adj"]
    base = p["close_adj"]
    mask = p["minute"].eq(buy_time)

    def _ic(fwd: pd.Series) -> float | None:
        df = pd.DataFrame({"trade_date": p["trade_date"], "f": p[factor_col], "r": fwd})[mask].dropna()
        v = ic_summary(ic_series(df, "f", "r"))["rank_ic"]
        return None if v is None or (isinstance(v, float) and np.isnan(v)) else round(float(v), 5)

    return {
        "+1bar": _ic(gc.shift(-1) / base - 1),
        "+4bar": _ic(gc.shift(-4) / base - 1),
        "EOD": _ic(gc.transform("last") / base - 1),
        "next_day": _ic_next_day(panel, factor_col, buy_time),
    }


def _ic_next_day(panel: pd.DataFrame, factor_col: str, buy_time: str) -> float | None:
    v = evaluate_factor_ic(panel, factor_col, buy_time, buy_time)["rank_ic"]
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else round(float(v), 5)


def residual_increment(panel: pd.DataFrame, base_cols: list[str], new_col: str,
                       buy_time: str = "10:00", sell_time: str = "14:45") -> dict:
    """新因子相对已有因子集的残差增量 IC（实验三核心指标）。"""
    fwd = _forward_ret_frame(panel, buy_time, sell_time)
    cols = list(dict.fromkeys(base_cols + [new_col]))
    fbuy = panel.loc[panel["minute"].eq(buy_time), ["trade_date", "symbol", *cols]].drop_duplicates(["trade_date", "symbol"]).copy()
    df = fbuy.merge(fwd, on=["trade_date", "symbol"], how="inner")
    # 逐日把 new_col 对 base_cols 回归取残差
    def _resid(g: pd.DataFrame) -> pd.Series:
        y = pd.to_numeric(g[new_col], errors="coerce")
        X = g[base_cols].apply(pd.to_numeric, errors="coerce")
        mask = y.notna() & X.notna().all(axis=1)
        out = pd.Series(np.nan, index=g.index)
        if mask.sum() < len(base_cols) + 3:
            return out
        Xm = np.column_stack([np.ones(mask.sum()), X[mask].to_numpy()])
        ym = y[mask].to_numpy()
        beta, *_ = np.linalg.lstsq(Xm, ym, rcond=None)
        out.loc[mask] = ym - Xm @ beta
        return out

    df["resid"] = df.groupby("trade_date", group_keys=False).apply(_resid)
    raw = ic_summary(ic_series(df.rename(columns={new_col: "f", "fwd_ret": "r"}), "f", "r"))
    res = ic_summary(ic_series(df.rename(columns={"resid": "f", "fwd_ret": "r"}), "f", "r"))
    return {
        "new_factor": new_col,
        "base_factors": base_cols,
        "raw_rank_ic": raw["rank_ic"],
        "residual_rank_ic": res["rank_ic"],
        # 边际增量 = |残差 IC| − |原始 IC|：新因子相对已有因子集的独立贡献（实验三核心指标）
        "increment": None if (raw["rank_ic"] is None or res["rank_ic"] is None) else round(
            abs(res["rank_ic"]) - abs(raw["rank_ic"]), 6),
        "residual_icir": res["icir"],
    }
