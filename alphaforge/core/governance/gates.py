"""统计准入门控（技术规格 收益紧缩 DSR/PBO/FDR 为准入硬门控）。

- DSR（Deflated Sharpe Ratio）：对多重试验下的 Sharpe 做紧缩，给出显著性概率。
- FDR（Benjamini-Hochberg）：对一组因子 IC t 检验 p 值控制错误发现率。
- PBO（Probability of Backtest Overfitting）：用 36 组合收益的样本内外排名一致性近似。
"""

from __future__ import annotations

import numpy as np
from scipy import stats


def deflated_sharpe(sharpe: float, n_obs: int, n_trials: int, skew: float = 0.0, kurt: float = 3.0) -> dict:
    """Bailey & López de Prado 的 DSR。sharpe 为（未年化）每期 Sharpe。

    SR0（多重试验下期望最大 Sharpe）= sqrt(V) · [(1-γ)Z(1-1/N) + γ Z(1-1/(N·e))]，
    其中 V 为 Sharpe 估计量的方差 ≈ (1 - skew·SR + (kurt-1)/4·SR²)/(n-1)。
    DSR = Φ((SR - SR0)/sqrt(V))。
    """
    if n_obs < 3 or n_trials < 1:
        return {"dsr": None, "sharpe0": None, "pass": False}
    var_sr = max(1 - skew * sharpe + (kurt - 1) / 4 * sharpe**2, 1e-9) / (n_obs - 1)
    sigma = np.sqrt(var_sr)
    if n_trials > 1:
        emc = 0.5772156649
        z1 = stats.norm.ppf(1 - 1.0 / n_trials)
        z2 = stats.norm.ppf(1 - 1.0 / (n_trials * np.e))
        sharpe0 = sigma * ((1 - emc) * z1 + emc * z2)
    else:
        sharpe0 = 0.0
    dsr = stats.norm.cdf((sharpe - sharpe0) / sigma)
    return {"dsr": float(dsr), "sharpe0": float(sharpe0), "per_period_sharpe": round(float(sharpe), 4),
            "n_trials": int(n_trials), "n_obs": int(n_obs), "pass": bool(dsr >= 0.95)}


def bh_fdr(pvalues: list[float], alpha: float = 0.10) -> dict:
    """Benjamini-Hochberg：返回每个 p 值是否被拒（显著）。"""
    p = np.asarray([x for x in pvalues if x is not None and np.isfinite(x)], dtype="float64")
    if p.size == 0:
        return {"alpha": alpha, "n": 0, "n_significant": 0, "threshold": None, "rejected": []}
    order = np.argsort(p)
    ranked = p[order]
    m = p.size
    thresh = alpha * (np.arange(1, m + 1) / m)
    passed = ranked <= thresh
    kmax = np.max(np.where(passed)[0]) if passed.any() else -1
    cutoff = ranked[kmax] if kmax >= 0 else 0.0
    rejected = (p <= cutoff).tolist()
    return {"alpha": alpha, "n": int(m), "n_significant": int(np.sum(rejected)),
            "threshold": float(cutoff), "rejected": rejected}


def pbo_combos(combo_returns: dict[str, list[float]], n_splits: int = 8, seed: int = 20260618) -> dict:
    """PBO 近似：把时间段随机二分为 IS/OOS，看 IS 最优组合在 OOS 的排名。

    combo_returns: {combo_name: 日收益序列}。PBO = OOS 排名落在后 50% 的频率。
    """
    names = list(combo_returns.keys())
    if len(names) < 3:
        return {"pbo": None, "n_combos": len(names)}
    # 各序列长度可能不一致，截断到公共最短长度对齐
    min_len = min(len(combo_returns[n]) for n in names)
    if min_len < 8:
        return {"pbo": None, "n_combos": len(names), "note": "样本期过短"}
    mat = np.array([combo_returns[n][:min_len] for n in names], dtype="float64")  # [C, T]
    T = mat.shape[1]
    if T < 8:
        return {"pbo": None, "n_combos": len(names), "note": "样本期过短"}
    rng = np.random.default_rng(seed)
    below = 0
    valid = 0
    with np.errstate(invalid="ignore"):
        for _ in range(n_splits):
            idx = rng.permutation(T)
            half = T // 2
            is_idx, oos_idx = idx[:half], idx[half:]
            is_perf = np.nanmean(mat[:, is_idx], axis=1)
            oos_perf = np.nanmean(mat[:, oos_idx], axis=1)
            if np.all(np.isnan(is_perf)) or np.all(np.isnan(oos_perf)):
                continue  # 全 NaN 切片无法定序，跳过（nanargmax 会崩）
            best = int(np.nanargmax(is_perf))
            oos_rank = stats.rankdata(oos_perf)[best] / len(names)  # 1=最好
            valid += 1
            if oos_rank <= 0.5:
                below += 1
    if valid == 0:
        return {"pbo": None, "n_combos": len(names), "note": "无有效切片（组合收益多为 NaN）"}
    pbo = below / valid
    return {"pbo": float(pbo), "n_combos": len(names), "n_splits": valid, "pass": bool(pbo <= 0.5)}
