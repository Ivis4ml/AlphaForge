"""IC 系列指标（汇报执行方案 §3，排除多空收益）。

指标集：RankIC（主）、Pearson IC、ICIR、IC>0 占比、|IC| 均值、IC t-stat。
ICIR = mean(RankIC)/std(RankIC)；t-stat = mean/ (std/sqrt(n))。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats


def ic_series(df: pd.DataFrame, factor_col: str, ret_col: str, by: str = "trade_date", min_n: int = 10) -> pd.DataFrame:
    """逐截面计算 Pearson IC 与 RankIC。返回 by 索引的 DataFrame。"""
    rows = []
    for key, g in df.groupby(by, sort=True):
        sub = g[[factor_col, ret_col]].dropna()
        if len(sub) < min_n or sub[factor_col].nunique() < 3:
            continue
        f, r = sub[factor_col].to_numpy(), sub[ret_col].to_numpy()
        pear = np.corrcoef(f, r)[0, 1] if np.std(f) > 0 and np.std(r) > 0 else np.nan
        rank = stats.spearmanr(f, r).correlation
        rows.append({by: key, "pearson_ic": pear, "rank_ic": rank, "n": int(len(sub))})
    return pd.DataFrame(rows)


def ic_summary(ic_df: pd.DataFrame) -> dict:
    """聚合 IC 时序为指标集（排除多空收益）。"""
    if ic_df.empty:
        return {k: None for k in ("rank_ic", "pearson_ic", "icir", "ic_positive_ratio", "abs_ic_mean", "ic_tstat", "n_periods")}
    rk = ic_df["rank_ic"].dropna()
    pe = ic_df["pearson_ic"].dropna()
    n = len(rk)
    std = rk.std(ddof=1)
    icir = rk.mean() / std if std and not np.isnan(std) else np.nan
    tstat = rk.mean() / (std / np.sqrt(n)) if std and n > 1 else np.nan
    return {
        "rank_ic": _f(rk.mean()),
        "pearson_ic": _f(pe.mean()),
        "icir": _f(icir),
        "ic_positive_ratio": _f((rk > 0).mean()),
        "abs_ic_mean": _f(rk.abs().mean()),
        "ic_tstat": _f(tstat),
        "n_periods": int(n),
    }


def portfolio_summary(daily_returns: pd.Series) -> dict:
    """组合日收益序列 -> 均值/波动/Sharpe/累计/胜率（毛价格收益，不计费）。"""
    r = daily_returns.dropna()
    if r.empty:
        return {"mean_return": None, "std": None, "sharpe": None, "cum_return": None, "win_rate": None, "n": 0}
    mean = r.mean()
    std = r.std(ddof=1)
    sharpe = (mean / std * np.sqrt(252)) if std and not np.isnan(std) else np.nan
    return {
        "mean_return": _f(mean),
        "std": _f(std),
        "sharpe": _f(sharpe),
        "cum_return": _f((1 + r).prod() - 1),
        "win_rate": _f((r > 0).mean()),
        "n": int(len(r)),
    }


def net_portfolio_summary(daily_returns: pd.Series, roundtrip_cost: float, turnover: float = 1.0) -> dict:
    """扣交易成本后的净收益汇总（顾问 I-1：净可投资收益）。

    36 组合为日度完整往返，turnover=1.0（每日全额买入+卖出）；net = gross − roundtrip_cost·turnover。
    """
    r = daily_returns.dropna()
    if r.empty:
        return {"net_mean_return": None, "net_sharpe": None, "net_cum_return": None,
                "net_win_rate": None, "cost_bps": round(roundtrip_cost * 1e4, 2), "turnover": turnover}
    net = r - roundtrip_cost * turnover
    std = net.std(ddof=1)
    sharpe = (net.mean() / std * np.sqrt(252)) if std and not np.isnan(std) else np.nan
    return {
        "net_mean_return": _f(net.mean()),
        "net_sharpe": _f(sharpe),
        "net_cum_return": _f((1 + net).prod() - 1),
        "net_win_rate": _f((net > 0).mean()),
        "cost_bps": round(roundtrip_cost * 1e4, 2),
        "turnover": turnover,
    }


def max_drawdown(daily_returns: pd.Series) -> float | None:
    """日收益序列的最大回撤（基于累计净值的最大峰谷跌幅，返回非负小数）。"""
    r = daily_returns.dropna()
    if r.empty:
        return None
    equity = (1 + r).cumprod()
    peak = equity.cummax()
    dd = (equity / peak - 1.0)
    return _f(-float(dd.min()))   # min 为最深谷（负），取相反数得非负回撤


def _f(x) -> float | None:
    if x is None:
        return None
    x = float(x)
    return None if (np.isnan(x) or np.isinf(x)) else x
