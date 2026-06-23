"""MCP server 最小特权暴露策略（migration.html §05：作为 server 的三级否定清单）。

作为 MCP server，alphaforge 把能力按最小特权分三级暴露给 Claude Desktop / Codex：

- **只读**（``READONLY``）：无副作用的读取（query_library / scorecard / data_freshness /
  caliber_snapshot / explain_term）。query_library 只暴露 mechanical + 血缘，annotation 只读且标注
  “不翻转机械判定”。
- **受治理任务**（``GOVERNED``）：异步、返回 run_id（run_pipeline / discover / backtest_combo）；
  caliber 白名单、门控不可放宽；holdout 由 physical_split 在 server 侧隔离，外部拿不到句柄。
- **永不暴露**（``NEVER``）：直接读 holdout · 改门控阈值 · 旁路 TrialCounter · 单独评估封闭段。
  这是**结构性否定清单**：:meth:`assert_not_forbidden` 对任一 NEVER 工具抛异常，且 server 中不存在
  任何把这四类能力暴露为工具的代码路径（holdout 不可达、门控不可放宽、TrialCounter 不可旁路、
  封闭段不可单独评估）。

本模块纯数据 + 纯判定，无副作用、无外部依赖，离线可单测。
"""

from __future__ import annotations

import enum

from alphaforge.kernel.guardrails.errors import GuardrailDenied


class Tier(str, enum.Enum):
    """暴露分级。"""

    READONLY = "只读"
    GOVERNED = "受治理任务"
    NEVER = "永不暴露"


class ExposurePolicyError(GuardrailDenied):
    """请求暴露/调用一个 NEVER 级（永不暴露）工具。属护栏拒绝，结构性不可绕过。"""


class ExposurePolicy:
    """MCP server 的三级暴露策略（可枚举的分级清单 + 硬否定）。

    三级以 ``frozenset`` 字面量声明（既可枚举、又不可在运行时被悄悄改写）：

    - :attr:`READONLY`：只读工具集（无副作用）。
    - :attr:`GOVERNED`：受治理任务工具集（异步返回 run_id，护栏不可放宽）。
    - :attr:`NEVER`：永不暴露工具集（结构性否定清单）。

    :meth:`is_allowed` 判定一个工具是否可经 server 暴露（只读或受治理为真，NEVER 或未知为假）。
    :meth:`tier` 返回工具所属分级。:meth:`assert_not_forbidden` 对 NEVER 工具抛
    :class:`ExposurePolicyError`，是 server 每次 dispatch 的第一道闸门。
    """

    #: 只读级：无副作用读取。
    READONLY: frozenset[str] = frozenset(
        {"query_library", "scorecard", "data_freshness", "caliber_snapshot", "explain_term"}
    )
    #: 受治理任务级：异步返回 run_id，护栏不可放宽。
    GOVERNED: frozenset[str] = frozenset({"run_pipeline", "discover", "backtest_combo"})
    #: 永不暴露级：结构性否定清单（holdout / 门控阈值 / TrialCounter / 单独评估封闭段）。
    NEVER: frozenset[str] = frozenset(
        {"read_holdout", "set_gate_threshold", "bypass_trial_counter", "eval_sealed_directly"}
    )

    #: NEVER 工具的结构性理由（人读，供审计与文档）。
    NEVER_RATIONALE: dict[str, str] = {
        "read_holdout": "holdout 物理隔离：外部调用者绝不获得 holdout 句柄（physical_split 在 server 侧隔离）。",
        "set_gate_threshold": "门控阈值为固化常量（DSR/FDR/RankIC），hard_gate 只收数据不收阈值，不可在调用处放宽。",
        "bypass_trial_counter": "试验计数经拦截器自动对共享 TrialCounter 自增，不存在旁路接口，杜绝 DSR 虚高。",
        "eval_sealed_directly": "封闭段仅经 sealed-once 账本评估一次；不暴露单独评估封闭段的入口。",
    }

    def tier(self, tool: str) -> Tier | None:
        """返回工具所属分级；未知工具返回 None（默认拒绝）。"""
        if tool in self.READONLY:
            return Tier.READONLY
        if tool in self.GOVERNED:
            return Tier.GOVERNED
        if tool in self.NEVER:
            return Tier.NEVER
        return None

    def is_allowed(self, tool: str) -> bool:
        """工具是否可经 server 暴露/调用：只读或受治理为真；NEVER 或未知为假（默认拒绝）。"""
        return tool in self.READONLY or tool in self.GOVERNED

    def is_forbidden(self, tool: str) -> bool:
        """工具是否属永不暴露级。"""
        return tool in self.NEVER

    def assert_not_forbidden(self, tool: str) -> None:
        """硬否定闸门：若 ``tool`` 属 NEVER 级，抛 :class:`ExposurePolicyError`。

        server 每次 dispatch 的第一步调用本方法，是 NEVER 级结构性不可达的强制点。

        Raises:
            ExposurePolicyError: ``tool`` 在 :attr:`NEVER` 否定清单中。
        """
        if tool in self.NEVER:
            reason = self.NEVER_RATIONALE.get(tool, "永不暴露级工具，结构性禁止。")
            raise ExposurePolicyError(f"工具 '{tool}' 属永不暴露级（migration.html §05 否定清单）：{reason}")

    def manifest(self) -> dict:
        """三级分级清单（可枚举），供审计 / server 文档展示。"""
        return {
            "readonly": sorted(self.READONLY),
            "governed": sorted(self.GOVERNED),
            "never": sorted(self.NEVER),
            "never_rationale": dict(self.NEVER_RATIONALE),
        }
