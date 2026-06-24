"""搜索引擎（SEARCH）：密封因子发现循环 + GRPO×NSGA-II 多目标组合搜索 + MCTS 树搜索 + 候选预筛。

四个子模块共用同一研究内核（core.factors / core.backtest / core.governance）与 kernel 运行时
（runtime.combine / runtime.toolkit）与子代理（subagents.swarm / proposer / critic），口径强制一致。

封闭段一次性不变量的结构强制（P0 不变量 2）：``run_discovery`` 与 ``run_group_search`` 的最终封闭
评估接受可选 ``ledger``（SealedOnceLedger）与 ``gate``（KernelGate）。二者给出时，封闭段评估经
``sealed_eval_once`` 包裹并要求 ``sealed_eval`` 能力令牌，重复封闭评估抛 ``SealedViolation``；为
None 时回落到原内存控制流（向后兼容）。
"""

from __future__ import annotations

from alphaforge.kernel.search.discovery import (
    DiscoveryConfig,
    run_discovery,
)
from alphaforge.kernel.search.group_search import (
    OBJ_KEYS,
    OBJ_LABEL,
    REWARD_MODES,
    crowding_distance,
    group_advantage,
    non_dominated_sort,
    run_group_search,
)
from alphaforge.kernel.search.loop import FactorSearchAgent
from alphaforge.kernel.search.mcts import blended_value, run_mcts_round
from alphaforge.kernel.search.prescreen import prescreen

__all__ = [
    # 预筛
    "prescreen",
    # 搜寻 Agent 主循环
    "FactorSearchAgent",
    # 发现
    "DiscoveryConfig",
    "run_discovery",
    # 组合搜索
    "run_group_search",
    "non_dominated_sort",
    "crowding_distance",
    "group_advantage",
    "OBJ_KEYS",
    "OBJ_LABEL",
    "REWARD_MODES",
    # MCTS
    "run_mcts_round",
    "blended_value",
]
