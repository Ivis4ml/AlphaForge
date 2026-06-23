"""机械硬门控（P0 不变量 4：门控阈值不可被调用方放松）。

原始代码里 DSR / FDR 的阈值散落为带默认值的参数，任何调用方都能传更宽的阈值放行一个本不
该通过的因子。本模块把准入阈值固化为模块级常量（caliber），``hard_gate`` 只接收数据、不接收
阈值参数，因而调用方（含顾问 / LLM）无法在调用处放松门控。

固化口径（caliber v1）：
- DSR_FLOOR = 0.95：Deflated Sharpe Ratio 下限（Bailey & López de Prado）。
- FDR_ALPHA = 0.10：Benjamini-Hochberg 错误发现率上限。
- RANK_IC_FLOOR = 0.02：样本外 RankIC 绝对值下限（与治理登记 admit 口径一致）。

顾问 / LLM 可在结果旁附注（advisory note），但 ``verdict['pass']`` 由本门机械计算，附注永远
无法翻转它。``hard_gate`` 是纯计算（除审计 emit 外无副作用），输入相同则结论相同。
"""

from __future__ import annotations

from typing import Optional, Sequence

from alphaforge.core.governance.gates import bh_fdr, deflated_sharpe
from alphaforge.kernel.io import emit

# ---- 固化准入口径（caliber v1）。这些常量不作为 hard_gate 参数暴露，调用方无法覆盖。----
CALIBER_VERSION = "gate-caliber-v1"
DSR_FLOOR: float = 0.95
FDR_ALPHA: float = 0.10
RANK_IC_FLOOR: float = 0.02


def hard_gate(
    *,
    sharpe: float,
    n_obs: int,
    n_trials: int,
    pvalues: Optional[Sequence[float]] = None,
    rank_ic: Optional[float] = None,
    skew: float = 0.0,
    kurt: float = 3.0,
) -> dict:
    """把 DSR + BH-FDR(+RankIC 下限) 合并为单一机械准入判定。

    阈值取自模块常量，不接受调用方传入；只接受数据（Sharpe、观测数、试验数、p 值、RankIC）。
    顾问可在返回 dict 的 ``advisory_notes`` 追加说明，但 ``pass`` 字段为机械计算，不可被翻转。

    判定规则（全部满足才 pass）：
    1. DSR >= DSR_FLOOR（多重检验紧缩后 Sharpe 显著）；
    2. 若提供 p 值：BH-FDR 在 FDR_ALPHA 下至少拒绝一个（存在显著因子）；未提供则该项视为满足；
    3. 若提供 rank_ic：|rank_ic| >= RANK_IC_FLOOR；未提供则该项视为满足。

    Args:
        sharpe: 每期（未年化）Sharpe。
        n_obs: 观测期数。
        n_trials: 全局试验计数（DSR 多重检验分母，应取自 TrialCounter.total）。
        pvalues: 一组因子 IC t 检验 p 值，用于 FDR；可为 None。
        rank_ic: 样本外 RankIC；可为 None。
        skew, kurt: 收益分布偏度 / 峰度（传给 DSR）。

    Returns:
        判定 dict，含机械 ``pass``、各子项结果、固化阈值快照、空的 ``advisory_notes`` 列表。
    """
    dsr_res = deflated_sharpe(sharpe=sharpe, n_obs=n_obs, n_trials=n_trials, skew=skew, kurt=kurt)
    dsr_val = dsr_res.get("dsr")
    dsr_pass = dsr_val is not None and float(dsr_val) >= DSR_FLOOR

    if pvalues is not None:
        fdr_res = bh_fdr(list(pvalues), alpha=FDR_ALPHA)
        fdr_pass = int(fdr_res.get("n_significant", 0)) >= 1
        fdr_applicable = int(fdr_res.get("n", 0)) >= 1
    else:
        fdr_res = {"alpha": FDR_ALPHA, "n": 0, "n_significant": 0, "threshold": None, "rejected": []}
        fdr_pass = True
        fdr_applicable = False

    if rank_ic is not None:
        ic_pass = abs(float(rank_ic)) >= RANK_IC_FLOOR
        ic_applicable = True
    else:
        ic_pass = True
        ic_applicable = False

    verdict_pass = bool(dsr_pass and fdr_pass and ic_pass)

    verdict = {
        "pass": verdict_pass,
        "caliber_version": CALIBER_VERSION,
        "thresholds": {
            "dsr_floor": DSR_FLOOR,
            "fdr_alpha": FDR_ALPHA,
            "rank_ic_floor": RANK_IC_FLOOR,
        },
        "dsr": {"value": dsr_val, "floor": DSR_FLOOR, "pass": dsr_pass, "detail": dsr_res},
        "fdr": {"alpha": FDR_ALPHA, "applicable": fdr_applicable, "pass": fdr_pass, "detail": fdr_res},
        "rank_ic": {"value": rank_ic, "floor": RANK_IC_FLOOR, "applicable": ic_applicable, "pass": ic_pass},
        "advisory_notes": [],  # 顾问 / LLM 可 append 说明；不参与 pass 计算。
        "note": "阈值为固化常量，不接受调用方覆盖；pass 为机械判定，附注不可翻转。",
    }

    emit(
        "gate",
        "硬门控判定：" + ("通过" if verdict_pass else "拒绝"),
        method="hard_gate",
        detail=(
            f"DSR={dsr_val}（下限 {DSR_FLOOR}，{'过' if dsr_pass else '不过'}）; "
            f"FDR 显著数={fdr_res.get('n_significant')}（{'过' if fdr_pass else '不过'}）; "
            f"RankIC={rank_ic}（下限 {RANK_IC_FLOOR}，{'过' if ic_pass else '不过'}）"
        ),
        metrics={"pass": verdict_pass, "dsr": dsr_val, "rank_ic": rank_ic,
                 "fdr_n_significant": fdr_res.get("n_significant")},
        level="good" if verdict_pass else "bad",
    )
    return verdict


__all__ = ["hard_gate", "CALIBER_VERSION", "DSR_FLOOR", "FDR_ALPHA", "RANK_IC_FLOOR"]
