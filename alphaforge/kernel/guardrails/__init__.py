"""护栏层（GUARDRAILS）：把诚实治理从流水线步骤升格为调用拦截器 + 三项 P0 结构不变量。

原始代码仅靠隐式单趟控制流保证若干诚实性质（migration.html §03）。本层把这些隐式保证升格为
持久、不可绕过的结构不变量，并把治理从 "流水线某一步" 升格为包裹每次 skill / tool / MCP 调用
的拦截器：

不变量与强制位置：
1. holdout 物理隔离 → 能力令牌门控（capability.py）。``physical_split`` 仍返回副本，但评估
   holdout / sealed 必须持作用域匹配、签名有效的 ``CapabilityToken``。
2. sealed 一次性 → 持久跨进程一次性账本（sealed_once.py）。键 =
   content_hash(panel_fingerprint, sealed_window, card_set_hash)；二次消费抛 ``SealedViolation``。
3. 试验计数诚实 → 评估经拦截器自动对共享 ``TrialCounter`` 自增（interceptors.py），不依赖各处
   自觉调用 ``.add()``，杜绝漏计导致的 DSR 虚高。
4. 门控不可放松 → 机械硬门控（gates.py）。DSR / FDR / RankIC 阈值为固化常量，``hard_gate``
   只收数据不收阈值，调用方（含顾问 / LLM）无法在调用处放松。

纯计算治理函数在 ``alphaforge.core.governance``；本层只在其外围强制不变量，不重新实现它们。
公共入口经本包导出：受治理评估只能经 ``intercept`` / ``GuardrailChain`` 且携带能力令牌进入。
"""

from __future__ import annotations

from alphaforge.kernel.guardrails.cache import CacheProvider, VersionPinnedCache
from alphaforge.kernel.guardrails.capability import (
    SCOPES,
    CapabilityToken,
    KernelGate,
)
from alphaforge.kernel.guardrails.errors import (
    CapabilityDenied,
    GuardrailDenied,
    GuardrailError,
    SealedViolation,
)
from alphaforge.kernel.guardrails.gates import (
    CALIBER_VERSION,
    DSR_FLOOR,
    FDR_ALPHA,
    RANK_IC_FLOOR,
    hard_gate,
)
from alphaforge.kernel.guardrails.interceptors import (
    GUARDED_SCOPES,
    SEARCH_CALL_TYPES,
    CallContext,
    GuardrailChain,
    GuardrailContext,
    intercept,
)
from alphaforge.kernel.guardrails.protocol import (
    Fold,
    TrialCounter,
    panel_fingerprint,
    physical_split,
    plan_budget,
    purged_walk_forward,
    walk_forward_ic,
)
from alphaforge.kernel.guardrails.sealed_once import (
    SealedOnceLedger,
    ledger_key,
    sealed_eval_once,
)

__all__ = [
    # 异常
    "GuardrailError",
    "SealedViolation",
    "CapabilityDenied",
    "GuardrailDenied",
    # 协议转出口 + 面板指纹
    "Fold",
    "TrialCounter",
    "physical_split",
    "plan_budget",
    "purged_walk_forward",
    "walk_forward_ic",
    "panel_fingerprint",
    # sealed-once
    "SealedOnceLedger",
    "ledger_key",
    "sealed_eval_once",
    # 能力令牌
    "CapabilityToken",
    "KernelGate",
    "SCOPES",
    # 机械硬门控
    "hard_gate",
    "CALIBER_VERSION",
    "DSR_FLOOR",
    "FDR_ALPHA",
    "RANK_IC_FLOOR",
    # 缓存强制
    "VersionPinnedCache",
    "CacheProvider",
    # 拦截器
    "GuardrailChain",
    "GuardrailContext",
    "CallContext",
    "intercept",
    "SEARCH_CALL_TYPES",
    "GUARDED_SCOPES",
]
