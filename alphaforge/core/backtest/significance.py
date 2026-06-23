"""回归显著性：IC 的 Newey-West HAC t 值 + Fama-MacBeth 截面回归（leader 要求做实）。

动机：原 ic_summary 的 t = mean/(std/sqrt(n)) 假设 IC 时序独立同分布；分钟线日度 IC
存在自相关，简单 t 会高估显著性。这里补两件事：

1. Newey-West HAC：对 RankIC 时序的均值做异方差与自相关稳健的 t 检验（Bartlett 核）。
2. Fama-MacBeth：逐日把次日收益对（标准化）因子做截面回归，取斜率序列，再对斜率序列
   做 Newey-West t 检验。这是横截面因子"是否真有定价能力"的标准回归显著性。

所有计算仅用于报告；不改变回测口径。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from alphaforge.core.backtest.metrics import _f, ic_series


def _nw_lag(n: int) -> int:
    """Newey-West 自动带宽：L = floor(4 (n/100)^(2/9))（Newey & West 1994 经验规则）。"""
    if n <= 2:
        return 0
    return max(1, int(np.floor(4.0 * (n / 100.0) ** (2.0 / 9.0))))


def newey_west_mean_t(x: np.ndarray, lag: int | None = None) -> dict:
    """对一维序列的均值做 HAC（Newey-West, Bartlett 核）t 检验。

    返回 mean / 简单 SE 与 t / HAC SE 与 t / 自相关阶 lag / 双侧 p 值 / 样本数。
    """
    x = np.asarray([v for v in x if v is not None and np.isfinite(v)], dtype="float64")
    n = len(x)
    if n < 3:
        return {"mean": _f(x.mean()) if n else None, "n": int(n), "lag": 0,
                "se_simple": None, "t_simple": None, "se_nw": None, "t_nw": None,
                "p_simple": None, "p_nw": None}
    mean = float(x.mean())
    e = x - mean
    gamma0 = float(np.mean(e * e))
    L = _nw_lag(n) if lag is None else max(0, lag)
    lrv = gamma0
    for l in range(1, L + 1):
        w = 1.0 - l / (L + 1.0)            # Bartlett 权重
        cov = float(np.mean(e[l:] * e[:-l]))
        lrv += 2.0 * w * cov
    lrv = max(lrv, 1e-18)
    var_mean_nw = lrv / n
    se_nw = float(np.sqrt(var_mean_nw))
    se_simple = float(x.std(ddof=1) / np.sqrt(n))
    t_simple = mean / se_simple if se_simple > 0 else np.nan
    t_nw = mean / se_nw if se_nw > 0 else np.nan
    df = n - 1
    p_simple = float(2 * (1 - stats.t.cdf(abs(t_simple), df))) if np.isfinite(t_simple) else None
    p_nw = float(2 * (1 - stats.t.cdf(abs(t_nw), df))) if np.isfinite(t_nw) else None
    return {"mean": _f(mean), "n": int(n), "lag": int(L),
            "se_simple": _f(se_simple), "t_simple": _f(t_simple), "p_simple": p_simple,
            "se_nw": _f(se_nw), "t_nw": _f(t_nw), "p_nw": p_nw}


def fama_macbeth(df: pd.DataFrame, factor_col: str, ret_col: str, by: str = "trade_date",
                 min_n: int = 10) -> dict:
    """Fama-MacBeth：逐日截面回归 ret ~ a + b·zscore(factor)，对斜率序列做 NW t 检验。

    因子在每个截面内标准化（均值 0 方差 1），使斜率 b 可解释为"因子暴露 1 个标准差对应的
    次日收益"。返回均值斜率、HAC SE/t、平均 R²、有效天数与逐日斜率序列。
    """
    betas, r2s, dates = [], [], []
    for key, g in df.groupby(by, sort=True):
        sub = g[[factor_col, ret_col]].dropna()
        if len(sub) < min_n or sub[factor_col].nunique() < 3:
            continue
        f = sub[factor_col].to_numpy(dtype="float64")
        r = sub[ret_col].to_numpy(dtype="float64")
        sd = f.std()
        if sd <= 0 or r.std() <= 0:
            continue
        fz = (f - f.mean()) / sd                      # 截面内标准化
        X = np.column_stack([np.ones(len(fz)), fz])
        beta, *_ = np.linalg.lstsq(X, r, rcond=None)
        pred = X @ beta
        ss_tot = float(np.sum((r - r.mean()) ** 2))
        ss_res = float(np.sum((r - pred) ** 2))
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else np.nan
        betas.append(float(beta[1]))
        r2s.append(r2)
        dates.append(key)
    nw = newey_west_mean_t(np.asarray(betas))
    return {
        "n_days": int(len(betas)),
        "mean_beta": nw["mean"],
        "se_nw": nw["se_nw"],
        "t_nw": nw["t_nw"],
        "p_nw": nw["p_nw"],
        "t_simple": nw["t_simple"],
        "lag": nw["lag"],
        "avg_r2": _f(np.nanmean(r2s)) if r2s else None,
        "beta_series": [{"trade_date": d, "beta": _f(b)} for d, b in zip(dates, betas)],
    }


def factor_significance(merged: pd.DataFrame, factor_col: str, ret_col: str,
                        buy_time: str, sell_time: str) -> dict:
    """对单个因子在某买卖组合下做完整显著性评估。

    merged: 含 trade_date / factor_col / ret_col 的逐票数据（买点截面 + 次日收益）。
    返回 RankIC 的 NW 检验、Fama-MacBeth 截面回归、IC 分布、以及一句可读结论。
    """
    ic_in = merged[["trade_date", factor_col, ret_col]].rename(columns={factor_col: "f", ret_col: "r"})
    ic_df = ic_series(ic_in, "f", "r")
    rank_series = ic_df["rank_ic"].dropna().to_numpy() if not ic_df.empty else np.array([])
    ic_nw = newey_west_mean_t(rank_series)
    fm = fama_macbeth(ic_in, "f", "r")

    # 结论：以 |NW t| ≥ 1.96（5%）为门槛；RankIC 与 FM 同时显著最强
    ic_sig = bool(ic_nw["t_nw"] is not None and abs(ic_nw["t_nw"]) >= 1.96)
    fm_sig = bool(fm["t_nw"] is not None and abs(fm["t_nw"]) >= 1.96)
    if ic_sig and fm_sig:
        verdict, level = "稳健显著（RankIC 与 Fama-MacBeth 在 NW 校正后均通过 5%）", "good"
    elif ic_sig or fm_sig:
        verdict, level = "弱显著（仅一项在 NW 校正后通过 5%）", "warn"
    else:
        verdict, level = "不显著（NW 校正后均未过 5%）", "bad"

    return {
        "factor": factor_col,
        "buy_time": buy_time,
        "sell_time": sell_time,
        "rank_ic_nw": ic_nw,
        "fama_macbeth": fm,
        "ic_distribution": [_f(v) for v in rank_series.tolist()],
        "verdict": verdict,
        "level": level,
        "method_note": ("RankIC t 值用 Newey-West（Bartlett 核，带宽 L=4(n/100)^(2/9)）做自相关稳健校正；"
                        "Fama-MacBeth 逐日截面回归次日收益对标准化因子，斜率序列再做 NW 检验。"),
    }
