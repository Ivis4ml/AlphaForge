"""护栏拦截器链（P0 不变量 3：试验计数诚实；以及对 1/2/4 的统一强制入口）。

``GuardrailChain`` 是包裹每一次 skill / tool / MCP 调用的前后拦截器，把四类不变量收敛到唯一
受控入口：

before(call_ctx)：
  - PIT / no-lookahead 检查钩子（提供 leakage_check 时执行，未过即 GuardrailDenied）；
  - 试验计数自增：search 类调用自动对共享 ``TrialCounter`` 调 ``.add()``，
    使 n_trials 不再依赖各处自觉调用（不变量 3）；
  - 能力检查：holdout / sealed 作用域的调用必须随附有效能力令牌，否则 CapabilityDenied（不变量 1）。

after(call_ctx, result)：
  - 写结构化审计事件（emit）；
  - 对评估类结果强制机械硬门控（hard_gate），门控判定为权威结论（不变量 4）。

不可绕过设计：sealed / holdout 评估的唯一受认可路径是经 ``intercept`` 且携带能力令牌；
sealed-once 一次性消费在 before 阶段以账本占用（``GuardrailContext.ledger``）。第三方技能即便
拿到 ``physical_split`` 的 holdout 副本，也无法在不经本链、不持有效令牌的情况下完成一次受认可
的评估并通过门控——因为受认可评估必须经 ``intercept`` 进入，而 intercept 在 before 即强制令牌
与一次性账本。
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from alphaforge.core.governance.protocol import TrialCounter
from alphaforge.kernel.guardrails.capability import CapabilityToken, KernelGate
from alphaforge.kernel.guardrails.errors import GuardrailDenied
from alphaforge.kernel.guardrails.gates import hard_gate
from alphaforge.kernel.guardrails.sealed_once import SealedOnceLedger, ledger_key
from alphaforge.kernel.io import emit

# 触发试验计数自增的调用类型（search 类）。
SEARCH_CALL_TYPES = ("search", "discovery", "candidate_eval", "combo_search", "group_search")
# 需要能力令牌的受治理作用域。
GUARDED_SCOPES = ("holdout_eval", "sealed_eval")


@dataclass
class GuardrailContext:
    """护栏运行上下文：贯穿一次运行的共享强制设施。

    Args:
        run_id: 运行标识。
        ledger: sealed-once 一次性账本（sealed 评估的一次性占用在此）。
        gate: 能力令牌门（签发 / 校验）。
        counter: 全局试验计数器（search 类调用自动自增）。
        sink: 可选审计 sink；None 时用 events 的进程默认（thread-local）sink。
    """

    run_id: str
    ledger: Optional[SealedOnceLedger] = None
    gate: Optional[KernelGate] = None
    counter: TrialCounter = field(default_factory=TrialCounter)
    sink: Any = None


@dataclass
class CallContext:
    """单次受拦截调用的描述。

    Args:
        name: 调用名（skill / tool / MCP 名）。
        call_type: 调用类型，见 ``SEARCH_CALL_TYPES``；search 类触发试验计数。
        scope: 作用域；属 ``GUARDED_SCOPES`` 的调用强制能力令牌。
        is_eval: 是否为评估类调用（其结果在 after 阶段过硬门控）。
        token: 随调用携带的能力令牌（受治理作用域必需）。
        panel_fingerprint: 本次调用面板的内容指纹（令牌校验 / 账本键用）。
        sealed_window: 封闭窗 (lo, hi)（sealed 账本键用）。
        card_set_hash: 卡片集合内容哈希（sealed 账本键用）。
        n_trials_add: search 类调用本次登记的试验数。
        leakage_check: 可选 no-lookahead 检查闭包，返回含 ``all_pass`` 的 dict。
        payload: 附加审计负载。
    """

    name: str
    call_type: str = "generic"
    scope: str = "research_only"
    is_eval: bool = False
    token: Optional[CapabilityToken] = None
    panel_fingerprint: str = ""
    sealed_window: tuple[str, str] = ("", "")
    card_set_hash: str = ""
    n_trials_add: int = 1
    leakage_check: Optional[Callable[[], dict]] = None
    payload: dict = field(default_factory=dict)


class GuardrailChain:
    """前后拦截器，是受治理评估的唯一受认可入口。

    Args:
        context: 共享护栏上下文。
    """

    def __init__(self, context: GuardrailContext) -> None:
        self.ctx = context

    # ---------- before ----------

    def before(self, call: CallContext) -> None:
        """调用前强制：PIT 检查、试验计数自增、能力令牌 + sealed-once 占用。

        Raises:
            GuardrailDenied: PIT / no-lookahead 检查未过。
            CapabilityDenied: 受治理作用域缺有效令牌（由 KernelGate.require 抛出）。
            SealedViolation: sealed 作用域键已被消费（由账本 consume 抛出）。
        """
        emit("info", f"护栏拦截（before）：{call.name}", method="GuardrailChain.before",
             detail=f"call_type={call.call_type} scope={call.scope}", level="info")

        # 1) PIT / no-lookahead 检查钩子。
        if call.leakage_check is not None:
            res = call.leakage_check()
            if not res.get("all_pass", False):
                emit("gate", "PIT/no-lookahead 检查未过，调用被拒绝",
                     method="GuardrailChain.before",
                     detail=f"{call.name} 存在疑似未来函数 / 泄漏。",
                     metrics={"leakage": res}, level="bad")
                raise GuardrailDenied(f"{call.name}: no-lookahead 检查未过，疑似未来函数泄漏。")

        # 2) 试验计数自增（不变量 3）：search 类调用无需各处自觉调用 .add()。
        if call.call_type in SEARCH_CALL_TYPES:
            self.ctx.counter.add(call.call_type, int(call.n_trials_add))
            emit("info", "试验计数自增", method="GuardrailChain.before",
                 detail=f"{call.call_type} += {call.n_trials_add}（n_trials={self.ctx.counter.total}）",
                 metrics={"call_type": call.call_type, "n_trials": self.ctx.counter.total}, level="info")

        # 3) 能力令牌校验（不变量 1）：holdout / sealed 作用域强制有效令牌。
        if call.scope in GUARDED_SCOPES:
            if self.ctx.gate is None:
                emit("gate", "受治理作用域缺少能力门（KernelGate）", method="GuardrailChain.before",
                     detail=f"{call.name} 作用域 {call.scope} 需令牌，但上下文未配置 gate。", level="bad")
                raise GuardrailDenied(f"{call.name}: 作用域 {call.scope} 需能力门，上下文未配置 KernelGate。")
            self.ctx.gate.require(call.token, call.scope, call.panel_fingerprint)

            # 4) sealed 作用域：在 before 即占用一次性账本（不变量 2）。
            if call.scope == "sealed_eval":
                if self.ctx.ledger is None:
                    emit("gate", "sealed 作用域缺少一次性账本", method="GuardrailChain.before",
                         detail=f"{call.name} 需 SealedOnceLedger，但上下文未配置。", level="bad")
                    raise GuardrailDenied(f"{call.name}: sealed 作用域需 SealedOnceLedger，上下文未配置。")
                key = ledger_key(call.panel_fingerprint, call.sealed_window, call.card_set_hash)
                self.ctx.ledger.consume(key, {"call": call.name, **call.payload})

    # ---------- after ----------

    def after(self, call: CallContext, result: Any) -> Any:
        """调用后强制：写审计事件；评估类结果过机械硬门控。

        若 result 为含评估指标的 dict（sharpe / n_obs / pvalues / rank_ic），则计算 hard_gate
        并把权威机械判定写入 ``result['hard_gate']``；门控判定为权威，调用方自报的 pass 不被采信。

        Returns:
            （可能附加了 ``hard_gate`` 的）result。
        """
        emit("result", f"护栏拦截（after）：{call.name}", method="GuardrailChain.after",
             detail=f"scope={call.scope} is_eval={call.is_eval}", level="info")

        if call.is_eval and isinstance(result, dict):
            verdict = self._enforce_gate(result)
            if verdict is not None:
                result = {**result, "hard_gate": verdict}
        return result

    def _enforce_gate(self, result: dict) -> Optional[dict]:
        """从评估结果取数据字段过机械硬门控；数据不足以判定时返回 None。"""
        if "sharpe" not in result or "n_obs" not in result:
            return None
        n_trials = int(result.get("n_trials", self.ctx.counter.total))
        return hard_gate(
            sharpe=float(result["sharpe"]),
            n_obs=int(result["n_obs"]),
            n_trials=n_trials,
            pvalues=result.get("pvalues"),
            rank_ic=result.get("rank_ic"),
            skew=float(result.get("skew", 0.0)),
            kurt=float(result.get("kurt", 3.0)),
        )

    # ---------- 包装器 ----------

    def run(self, call: CallContext, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """以 before → fn → after 的顺序执行一次受拦截调用。

        before 抛出任何护栏异常时 fn 不被执行（评估不发生）。这是 sealed / holdout 评估的唯一
        受认可执行路径。
        """
        self.before(call)
        result = fn(*args, **kwargs)
        return self.after(call, result)

    def intercept(self, call: CallContext) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """装饰器形式：用给定 CallContext 包裹一个函数，使其每次调用都过 before/after。

        用法::

            @chain.intercept(CallContext(name="sealed_ic", scope="sealed_eval", ...))
            def evaluate(...): ...

        被装饰函数在缺令牌 / 重复消费 / PIT 未过时根本不会执行其函数体。
        """
        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                return self.run(call, fn, *args, **kwargs)
            return wrapper
        return deco


def intercept(chain: GuardrailChain, call: CallContext, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """函数式入口：经护栏链执行一次受拦截调用（等价 ``chain.run``）。

    这是第三方技能访问 sealed / holdout 评估的唯一受认可调用形式：必须传入 chain 与携带令牌的
    CallContext，护栏在 before 阶段强制不变量 1/2/3，在 after 阶段强制不变量 4。
    """
    return chain.run(call, fn, *args, **kwargs)


__all__ = [
    "GuardrailChain",
    "GuardrailContext",
    "CallContext",
    "intercept",
    "SEARCH_CALL_TYPES",
    "GUARDED_SCOPES",
]
