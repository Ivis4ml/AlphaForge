"""Alpha / Beta 归因（Round 4 核心）。

把【选中因子的组合净收益序列】对基准指数日收益回归：组合净收益 ≈ alpha + beta·指数收益。
据此把收益分解为"市场 beta 暴露"与"残差 alpha"，回答做策略反馈的要害——
看似有超额、若来自高 beta 只等于对指数加杠杆（净 beta 偏离 1 而残差 alpha 不显著），不是真 alpha。

口径与隔离（评审 H5/M-6）：
- 必须用【净收益】序列（build_portfolio.daily 的 net_realized），不得用 gross 或毛超额，否则对成本 overclaim。
- 组合 beta 必须只在 research 段拟合（physical_split 的 train+val，封闭段排除）；要报 holdout 须走封闭评估
  同一受控通道并分 segment 标注，不在完整面板上混算。
- beta 仅相对【单一指数】（默认 000300）的市场暴露，非真实行业/市值多因子风险模型（DATA_GAP）；
  "是否只是加杠杆"为启发式诊断，非对未来或元博弈的预测。
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _ols_hac(y: np.ndarray, x: np.ndarray) -> dict:
    """一元 OLS y = alpha + beta·x，配 Newey-West HAC 标准误（日度收益有自相关，朴素 SE 高估显著性）。

    返回 alpha/beta 点估计、HAC 标准误与 t 值、R²、滞后阶 L、样本数 n。
    """
    n = len(y)
    X = np.column_stack([np.ones(n), x])
    XtX_inv = np.linalg.pinv(X.T @ X)   # 伪逆：基准近常数等退化情形不抛 LinAlgError（评审 M-6）
    coef = XtX_inv @ (X.T @ y)
    resid = y - X @ coef
    # Newey-West 滞后阶（Newey-West 1994 经验规则）
    lag = max(1, int(np.floor(4.0 * (n / 100.0) ** (2.0 / 9.0))))
    u = X * resid[:, None]                      # n×2 的得分
    S = u.T @ u
    for l in range(1, min(lag, n - 1) + 1):
        w = 1.0 - l / (lag + 1.0)               # Bartlett 核
        G = u[l:].T @ u[:-l]
        S += w * (G + G.T)
    cov = XtX_inv @ S @ XtX_inv
    se = np.sqrt(np.clip(np.diag(cov), 0.0, None))
    tss = float(((y - y.mean()) ** 2).sum())
    r2 = 1.0 - float(resid @ resid) / tss if tss > 0 else None
    alpha, beta = float(coef[0]), float(coef[1])
    a_se, b_se = float(se[0]), float(se[1])
    return {
        "alpha": alpha, "beta": beta, "alpha_se_nw": a_se, "beta_se_nw": b_se,
        "alpha_t_nw": (alpha / a_se) if a_se > 0 else None,
        "beta_t_nw": (beta / b_se) if b_se > 0 else None,
        "beta_minus1_t_nw": ((beta - 1.0) / b_se) if b_se > 0 else None,
        "r2": (round(r2, 4) if r2 is not None else None), "lag": lag, "n": n,
    }


def alpha_beta_decompose(
    port_daily_net: pd.Series,
    bench_ret: pd.Series,
    *,
    segment: str,
    min_days: int = 30,
) -> dict:
    """组合净日收益对基准日收益回归，做 alpha/beta 归因。

    port_daily_net：index=trade_date 的组合【净】日收益（建议取 build_portfolio.daily 的 net_realized）。
    bench_ret：index=trade_date 的基准指数日收益（benchmark_daily_returns 产物）。
    segment：数据段标注（research / full_sample / holdout），写入产物，杜绝读者误判口径。

    本函数【不接收完整面板】，只接收已切好段的两条日收益序列；调用方负责限定 research 段（见模块说明）。
    """
    caveat = ("组合端为扣成本净收益，基准端为指数价格收益；beta 仅相对单一指数的市场暴露，"
              "非真实行业/市值多因子风险模型（DATA_GAP）。'是否只是加杠杆'为启发式诊断，"
              "描述该组合在本段的历史暴露，非对未来或元博弈的预测。")
    if port_daily_net is None or len(port_daily_net) == 0:
        return {"segment": segment, "n_days": 0, "available": False,
                "reason": "组合无日收益序列", "caveat": caveat}

    df = pd.concat([pd.Series(port_daily_net, name="port"),
                    pd.Series(bench_ret, name="bench")], axis=1).dropna()
    n = int(len(df))
    if n < min_days:
        return {"segment": segment, "n_days": n, "available": False,
                "reason": "insufficient_sample",
                "detail": f"对齐后仅 {n} 个交易日（<{min_days}），样本不足以稳健拟合 beta，不下判定。",
                "caveat": caveat}

    fit = _ols_hac(df["port"].to_numpy(dtype=float), df["bench"].to_numpy(dtype=float))
    net_beta = fit["beta"]
    resid_alpha = fit["alpha"]                      # 残差 alpha = 截距（日均净 alpha 收益）
    alpha_t = fit["alpha_t_nw"]
    beta_t = fit["beta_t_nw"]
    beta_m1_t = fit["beta_minus1_t_nw"]
    r2 = fit["r2"]                                  # beta 解释的【方差】占比（非收益占比）

    alpha_significant = bool(alpha_t is not None and abs(alpha_t) >= 2.0)
    beta_dominates = bool(r2 is not None and r2 > 0.5)
    leveraged = bool(beta_m1_t is not None and abs(beta_m1_t) >= 2.0 and net_beta > 1.0)
    # 疑似 beta 伪 alpha：残差 alpha 不显著，且收益方差主要由市场 beta 解释
    pseudo_alpha = bool((not alpha_significant) and beta_dominates)

    if pseudo_alpha and leveraged:
        verdict = (f"收益方差 {int((r2 or 0) * 100)}% 由市场 beta 解释、残差 alpha 不显著（|t|={_fmt(alpha_t)}），"
                   f"且净 beta {net_beta:.2f}>1 显著（相当于对指数加杠杆），疑似 beta 伪 alpha。")
        level = "warn"
    elif pseudo_alpha:
        verdict = (f"残差 alpha 不显著（|t|={_fmt(alpha_t)}），收益方差 {int((r2 or 0) * 100)}% 由市场 beta 解释，"
                   "独立 alpha 证据不足。")
        level = "warn"
    elif alpha_significant:
        verdict = (f"残差 alpha 显著（日均 {resid_alpha:.5f}，|t|={_fmt(alpha_t)}），净 beta {net_beta:.2f}，"
                   "存在剥离市场 beta 后的独立 alpha 证据。")
        level = "good"
    else:
        verdict = f"残差 alpha 不显著（|t|={_fmt(alpha_t)}），净 beta {net_beta:.2f}，证据中性。"
        level = "info"

    return {
        "segment": segment, "available": True, "n_days": n,
        "net_beta": round(net_beta, 4),
        "net_beta_t_nw": _r(beta_t), "net_beta_minus1_t_nw": _r(beta_m1_t),
        "residual_alpha_net": round(resid_alpha, 6), "residual_alpha_t_nw": _r(alpha_t),
        "beta_explained_var_ratio": r2,            # R²：beta 解释的方差占比（命名明确，非收益占比）
        "residual_alpha_significant": alpha_significant,
        "beta_dominates_variance": beta_dominates,
        "leverage_like": leveraged,
        "pseudo_alpha_suspected": pseudo_alpha,
        "verdict": verdict, "level": level,
        "nw_lag": fit["lag"],
        "caveat": caveat,
    }


def _fmt(x) -> str:
    return "—" if x is None else f"{abs(x):.2f}"


def _r(x):
    return None if x is None else round(float(x), 3)
