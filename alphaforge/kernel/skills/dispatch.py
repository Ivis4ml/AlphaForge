"""dispatch —— 技能调用的唯一受治理入口（§04）。

``dispatch(skill_name, inputs, ctx)`` 是配方层（Skill）执行的受认可路径：

1. resolve：从 registry 取描述符 + run 可调用。
2. enforce：构造 ``CallContext`` 并经 ``GuardrailChain.before`` 强制护栏——
   - 试验计数（仅搜索型，counts_dsr=True，对全局 ``TrialCounter`` 自增，作 DSR 分母）；
   - 能力 / 封闭段门控（touches_sealed=controlled → scope=holdout_eval，dispatch 边界校验
     调用方持有效令牌，但封闭段一次性消费在被包装入口内部的 sealed_eval_once；
     never / forbidden → research_only，结构上不触碰封闭段）；
   - PIT / no-lookahead 钩子（描述符声明 no_lookahead 时挂接）。
3. run：执行被绑定的 run 闭包（其内部把被包装的入口经护栏拦截器调用）。
4. after：写审计事件，返回 ``{outputs, audit}``。

不可绕过设计（§04 三方零信任）：``touches_sealed=forbidden`` 的技能在 dispatch 中以
``research_only`` scope 进入，永远不会被签发 sealed/holdout 令牌，故"单独评估封闭段"对它
结构上不可达；它也不能在调用处放宽 caliber / guardrails（描述符为不可变值对象，dispatch
不读取调用方传入的护栏覆盖）。

参数语义：``inputs`` 只承载描述符 ``inputs`` 暴露的、与口径无关的研究参数；caliber /
guardrails / required_* 不在 inputs 内，运行时不可被调用方覆盖。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from alphaforge.kernel.guardrails import (
    CallContext,
    GuardrailChain,
    GuardrailContext,
    TrialCounter,
)
from alphaforge.kernel.io import emit
from alphaforge.kernel.skills.descriptor import SkillDescriptor


@dataclass
class SkillContext:
    """技能调用上下文：贯穿一次 dispatch 的共享设施（不含可被覆盖的护栏）。

    Args:
        registry: 解析技能的 ``SkillRegistry``。
        guardrails: 护栏运行上下文（counter / gate / ledger / sink）；None 时用本地新建。
        run_id: 运行标识（审计用）。
        cfg: 可选 AppConfig（透传给 run 闭包，用于构建 provider / 入口默认口径）。
        token: 可选能力令牌（controlled 技能的封闭段评估需要）。
        extra: 透传给 run 闭包的附加运行设施（如已构建面板 panel、registry 等）。
    """

    registry: Any
    guardrails: Optional[GuardrailContext] = None
    run_id: str = "skill-dispatch"
    cfg: Any = None
    token: Any = None
    extra: dict = field(default_factory=dict)

    def guardrail_context(self) -> GuardrailContext:
        """返回（或惰性新建）护栏运行上下文。"""
        if self.guardrails is None:
            self.guardrails = GuardrailContext(run_id=self.run_id, counter=TrialCounter())
        return self.guardrails


def dispatch(skill_name: str, inputs: Optional[dict] = None, ctx: Optional[SkillContext] = None) -> dict:
    """经护栏拦截器调用一个技能，返回 ``{outputs, audit}``。

    Args:
        skill_name: 已注册技能名。
        inputs: 与口径无关的研究参数 dict（仅描述符 inputs 暴露的字段生效）。
        ctx: ``SkillContext``；None 时新建（含本地 TrialCounter，不绑定 gate/ledger，
             即只能跑 touches_sealed != controlled 的技能）。

    Returns:
        dict：``{"skill", "version", "outputs", "audit"}``。audit 含 counts_dsr /
        touches_sealed / n_trials_after / data_segments / caliber_ref。

    Raises:
        KeyError: 技能未注册。
        ValueError: 技能未绑定 run 可调用。
        GuardrailDenied / CapabilityDenied / SealedViolation: 护栏拦截未过（before 阶段抛出，
            被包装入口不会执行）。
    """
    inputs = dict(inputs or {})
    ctx = ctx or SkillContext(registry=None)

    if ctx.registry is None:
        raise ValueError("SkillContext.registry 未设置，无法解析技能。")

    desc: SkillDescriptor = ctx.registry.get(skill_name)
    run = ctx.registry.get_run(skill_name)
    if run is None:
        raise ValueError(f"技能 {skill_name!r} 未绑定 run 可调用（仅描述符已注册）。")

    gctx = ctx.guardrail_context()
    chain = GuardrailChain(gctx)

    # 仅搜索型（counts_dsr）登记试验：call_type=search 触发拦截器对 TrialCounter 自增。
    # 评估型 / 接入型 / 探针型 call_type=generic，不消耗试验预算。
    if desc.counts_dsr:
        call_type = "search"
        n_trials_add = desc.planned_trials
    else:
        call_type = "generic"
        n_trials_add = 0

    call = CallContext(
        name=desc.name,
        call_type=call_type,
        scope=desc.sealed_scope,            # controlled→sealed_eval；其余 research_only
        is_eval=False,                       # 技能产出非单一评估 dict；门控在被包装入口内部强制
        token=ctx.token,
        n_trials_add=n_trials_add,
        payload={
            "owner": desc.owner,
            "kind": desc.kind,
            "version": desc.version,
            "touches_sealed": desc.touches_sealed,
            "data_segments": list(desc.data_segments),
            "counts_dsr": desc.counts_dsr,
        },
    )

    emit("phase", f"技能调度：{desc.name}", method="dispatch", phase="技能",
         thinking=f"owner={desc.owner} kind={desc.kind} touches_sealed={desc.touches_sealed} "
                  f"counts_dsr={desc.counts_dsr}",
         detail=desc.description, level="info")

    # before：试验计数 / 能力门 / PIT 钩子。run：执行被绑定闭包（内部经拦截器调入口）。
    chain.before(call)
    outputs = run(inputs, ctx)
    chain.after(call, {"skill": desc.name})

    audit = {
        "skill": desc.name,
        "version": desc.version,
        "owner": desc.owner,
        "kind": desc.kind,
        "touches_sealed": desc.touches_sealed,
        "sealed_scope": desc.sealed_scope,
        "counts_dsr": desc.counts_dsr,
        "planned_trials": desc.planned_trials,
        "data_segments": list(desc.data_segments),
        "caliber_ref": desc.caliber.get("ref"),
        "n_trials_after": int(gctx.counter.total),
        "calls_skills": list(desc.calls_skills),
    }
    emit("result", f"技能完成：{desc.name}", method="dispatch", phase="技能",
         metrics={"n_trials_after": audit["n_trials_after"], "counts_dsr": desc.counts_dsr},
         level="good")

    return {"skill": desc.name, "version": desc.version, "outputs": outputs, "audit": audit}


__all__ = ["dispatch", "SkillContext"]
