"""因子提议器：从经济逻辑生成候选因子（DSL 规格）。

两条路径：
- LLM：基于因子机制 + action space 提示，输出 JSON 规格。
- 离线确定性回退：基于因子 DSL 的经济动机模板变体（风险调整、横截面 rank、参数变体、跨类交互），
  无 API key 也能产出可评估的候选，且结果可复现。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from alphaforge.config import AgentConfig
from alphaforge.core.factors import dsl
from alphaforge.core.factors.registry import FactorSpec
from alphaforge.core.utils import get_logger
from alphaforge.kernel import llm

log = get_logger("alphaforge.kernel.subagents.proposer")
PROMPT_DIR = Path(__file__).resolve().parent.parent.parent / "prompts"


def _offline_variants(base: FactorSpec, n: int) -> list[dict]:
    """对一个基因子生成一组多样、非退化的经济动机变体（确定性）。

    统一以基因子的"主信号"为核心，套用横截面排名/标准化、流动性加权、风险调整、
    路径效率过滤、短窗平滑、与短期反转交互等变换；自动跳过 div 自比这类退化变体。
    """
    w = base.lookback or 20
    fid = base.factor_id
    if base.category == "short_reversal":
        sig: Any = {"op": "neg", "arg": f"ret_{w}"}
    elif base.category == "short_momentum":
        sig = f"ret_{w}"
    else:
        sig = _proxy_signal(base)
    is_vol = isinstance(sig, str) and sig == f"vol_{w}"

    specs: list[tuple[str, Any, str]] = [
        (f"{fid}_csrank", {"op": "rank_cs", "arg": sig}, "横截面分位排名，弱化量纲与极端值。"),
        (f"{fid}_zscore", {"op": "zscore_cs", "arg": sig}, "横截面稳健标准化，便于跨股比较。"),
        (f"{fid}_amtw", {"op": "mul", "args": [sig, {"op": "rank_cs", "arg": "amount"}]},
         "按成交额分位加权，强调高关注度/高流动性个股。"),
        (f"{fid}_pathfilter", {"op": "mul", "args": [sig, f"path_eff_{w}"]},
         "乘路径效率，过滤低噪声单边趋势、强调持续性。"),
        (f"{fid}_smooth", {"op": "roll", "arg": sig, "window": max(2, w // 2), "agg": "mean"},
         "短窗平滑，抑制分钟级噪声误触发。"),
        (f"{fid}_revint", {"op": "mul", "args": [{"op": "zscore_cs", "arg": sig}, {"op": "neg", "arg": f"ret_{w}"}]},
         "与短期反转交互，捕捉量价背离下的回归。"),
        (f"{fid}_amtsurge", {"op": "mul", "args": [{"op": "zscore_cs", "arg": sig}, {"op": "zscore_cs", "arg": f"amt_surge_{w}"}]},
         "与放量异动交互，强调资金驱动的信号。"),
        (f"{fid}_resid", {"op": "resid_cs", "arg": sig},
         "对市值/流动性代理截面正交化，提取剔除风格 beta 后的独立 alpha。"),
        (f"{fid}_skewint", {"op": "mul", "args": [{"op": "zscore_cs", "arg": sig}, {"op": "neg", "arg": f"skew_{w}"}]},
         "与收益负偏度交互，规避彩票型高估个股。"),
    ]
    if not is_vol:  # 风险调整：除以同窗波动；主信号本身是波动时跳过（避免 div 自比退化）
        specs.insert(3, (f"{fid}_riskadj", {"op": "div", "args": [sig, f"vol_{w}"]},
                         "按近窗波动归一（风险调整 / 信息比形式），抑制高波动假信号。"))

    return [_mk(base, cid, spec, mech) for cid, spec, mech in specs][:n]


def _proxy_signal(base: FactorSpec):
    """为非反转/动量类因子给一个可评估的近似基信号。"""
    w = base.lookback or 20
    mapping = {
        "amount_surge": f"amt_surge_{w}",
        "volatility": f"vol_{w}",
        "path_eff": f"path_eff_{w}",
    }
    for key, sig in mapping.items():
        if base.factor_id.startswith(key):
            return sig
    return {"op": "neg", "arg": f"ret_{w}"}


def _mk(base: FactorSpec, cid: str, spec, mechanism: str) -> dict:
    return {
        "candidate_id": cid,
        "base": base.factor_id,
        "category": base.category,
        "horizon_class": base.horizon_class,
        "dsl_spec": spec,
        "formula": dsl.describe(spec),
        "mechanism": mechanism,
        "origin": "llm_variant",
    }


def propose(base: FactorSpec, n: int, agent_cfg: AgentConfig) -> list[dict]:
    """对单个基因子提议 n 个改进变体。LLM 不可用时走离线模板。"""
    text = None
    if llm.available(agent_cfg.provider):
        sys = _read_prompt("factor_generation_main.md")
        prompt = (
            f"基因子: {base.factor_id}\n类别: {base.category}\n公式: {base.formula}\n机制: {base.mechanism}\n"
            f"可用算子与基信号(action space): {dsl.ACTION_SPACE}\n"
            f"请仅凭经济逻辑给出 {n} 个改进变体，输出 JSON 数组，每项含 "
            f'{{"candidate_id","dsl_spec","mechanism"}}，dsl_spec 用给定算子语法。严禁未来函数。'
        )
        text = llm.complete(prompt, sys, agent_cfg.provider, agent_cfg.model)
    if text:
        specs = llm.parse_specs(text)
        out = []
        for s in specs[:n]:
            if not isinstance(s, dict) or "dsl_spec" not in s:
                continue
            try:
                formula = dsl.describe(s["dsl_spec"])  # describe 已永不抛错，仍逐项兜底
            except Exception:  # noqa: BLE001
                continue
            out.append({
                "candidate_id": s.get("candidate_id", f"{base.factor_id}_llm{len(out)}"),
                "base": base.factor_id, "category": base.category, "horizon_class": base.horizon_class,
                "dsl_spec": s["dsl_spec"], "formula": formula,
                "mechanism": s.get("mechanism", ""), "origin": "llm_variant",
            })
        if out:
            return out
        log.info("LLM 输出无法解析为 DSL，回退离线模板。")
    return _offline_variants(base, n)


def _read_prompt(name: str) -> str:
    p = PROMPT_DIR / name
    return p.read_text(encoding="utf-8") if p.exists() else ""
