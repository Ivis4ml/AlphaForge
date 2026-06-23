"""MCP SERVER：按最小特权把 alphaforge 能力暴露给 Claude Desktop / Codex（migration.html §05）。

作为 MCP **server**，本模块定义可暴露的工具（带 JSON schema）、本地 dispatch 调度，以及可选的真实
stdio MCP 服务。三级最小特权由 :class:`~alphaforge.kernel.mcp.exposure_policy.ExposurePolicy` 强制：

- **只读**（无副作用）：``query_library`` / ``scorecard`` / ``data_freshness`` / ``caliber_snapshot`` /
  ``explain_term``。query_library 只暴露 mechanical + 血缘，annotation 只读且附“不翻转机械判定”注记。
- **受治理任务**（异步，返回 run_id；进度经 ``read_events(since)`` 轮询）：``run_pipeline`` /
  ``discover`` / ``backtest_combo``。caliber 白名单、门控不可放宽；holdout 由 physical_split 在 server
  侧隔离，外部调用者拿不到 holdout 句柄。
- **永不暴露**：直接读 holdout · 改门控阈值 · 旁路 TrialCounter · 单独评估封闭段。本 server 中**不存在**
  任何把这四类能力暴露为工具的代码路径；且每次 dispatch 第一步即 ``assert_not_forbidden``。

离线安全：导入与实例化不需要 ``mcp`` python 包。:meth:`tool_manifest` / :meth:`dispatch` 始终可用；
:meth:`run_stdio` 仅在 ``mcp`` 包可导入时启用真实 stdio server，否则记录缺包并退回本地模式。

依赖约束（铁律）：kernel 不在模块顶层 import apps；受治理任务的 handler 在方法内函数级 import
``run_pipeline`` / ``run_discovery``。
"""

from __future__ import annotations

import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from alphaforge.config import PROJECT_ROOT
from alphaforge.core.utils import get_logger
from alphaforge.kernel.io.events import read_events, register_cancel
from alphaforge.kernel.io.freshness import build_data_freshness
from alphaforge.kernel.mcp.exposure_policy import ExposurePolicy, Tier
from alphaforge.kernel.runtime.artifacts import list_runs, read_artifact
from alphaforge.kernel.runtime.toolkit import TOOL_REGISTRY, caliber

log = get_logger("alphaforge.kernel.mcp.server")

RUNS_DIR = PROJECT_ROOT / "runs"

# 可选 mcp python 包（缺失不影响导入 / tool_manifest / dispatch）。
try:  # pragma: no cover - 取决于环境是否装了 mcp 包
    import mcp as _mcp  # type: ignore  # noqa: F401

    HAS_MCP_PKG = True
except Exception:  # noqa: BLE001
    _mcp = None  # type: ignore
    HAS_MCP_PKG = False


# query_library 只读视图的固定注记：人工 annotation 永不翻转机械判定。
ANNOTATION_READONLY_NOTE = (
    "annotation 只读：人工标注（notes/tags/human_verdict）与机械判定物理隔离，"
    "永远不能改写或翻转 mechanical（status / 各 IC / gate）。")

# 术语词典（explain_term 只读查询；无外部依赖）。
GLOSSARY: dict[str, str] = {
    "rank_ic": "横截面 Spearman 秩相关（RankIC）：因子值与前向收益的截面单调一致性；主评估指标。",
    "icir": "RankIC 的信息比率：IC 序列均值 / 标准差，衡量 IC 的稳定性。",
    "dsr": "Deflated Sharpe Ratio：对多重试验与非正态做收缩后的夏普，抗多重比较虚高。",
    "pbo": "Probability of Backtest Overfitting：组合在样本外跑输中位数的概率，过拟合诊断。",
    "fdr": "False Discovery Rate：多重假设检验下的错误发现率（Benjamini-Hochberg），用作硬门控。",
    "sealed": "封闭段（holdout）：物理隔离的样本外段，仅经 sealed-once 账本评估一次，不可重复消费。",
    "pit": "Point-In-Time：按信息可得时刻（available_time）切片，杜绝时间维前视。",
    "data_gap": "数据缺口标记：覆盖不足 / 离线 / 一致性超阈时显式标注，不静默补值。",
    "trial_counter": "全局试验计数器：经拦截器自动自增，供 DSR 用真实 n_trials，不可旁路。",
    "caliber": "口径快照：各入口共享的评估底座（成本 / 中性化 / 标准化 / IC 方法 / 封闭协议 / LLM 模式）。",
}


class GovernedTask:
    """一个受治理异步任务的句柄（返回给外部调用者的 run_id + 状态）。"""

    def __init__(self, run_id: str, tool: str) -> None:
        self.run_id = run_id
        self.tool = tool
        self.status = "running"
        self.error: Optional[str] = None
        self.thread: Optional[threading.Thread] = None

    def as_dict(self) -> dict:
        return {"run_id": self.run_id, "tool": self.tool, "status": self.status, "error": self.error}


class AlphaForgeMcpServer:
    """alphaforge 的 MCP server：最小特权工具暴露 + 本地 dispatch + 可选 stdio。

    每个工具声明 JSON schema（:meth:`tool_manifest`）。只读工具同步返回结果；受治理任务异步执行
    （起线程）并立即返回 run_id，进度经 :meth:`poll_events` / ``read_events(since)`` 轮询。

    Args:
        runs_dir: 运行产物根目录（默认项目 runs/）。
        alpha_store_path: AlphaStore 资产库路径（默认 AlphaStore 内置默认路径）。
        policy: 暴露策略（默认 :class:`ExposurePolicy`）。
    """

    def __init__(
        self,
        runs_dir: str | Path | None = None,
        alpha_store_path: str | Path | None = None,
        policy: Optional[ExposurePolicy] = None,
    ) -> None:
        self.runs_dir = Path(runs_dir) if runs_dir is not None else RUNS_DIR
        self.alpha_store_path = Path(alpha_store_path) if alpha_store_path is not None else None
        self.policy = policy or ExposurePolicy()
        self.has_mcp_pkg = HAS_MCP_PKG
        self._tasks: dict[str, GovernedTask] = {}
        self._tasks_lock = threading.Lock()

    # ==================================================================
    # 工具清单（带 JSON schema）；不依赖 mcp 包，离线可用。
    # ==================================================================
    def _tool_specs(self) -> list[dict]:
        """所有可暴露工具的声明（name / tier / description / inputSchema）。

        仅声明只读 + 受治理两级工具；永不暴露级**不在此出现**（结构性不可达）。
        """
        return [
            # -------- 只读（无副作用）--------
            {
                "name": "query_library",
                "tier": Tier.READONLY.value,
                "description": (
                    "查询跨 run alpha 资产库：只暴露 mechanical（status/各 IC/gate）+ 血缘 lineage，"
                    f"annotation 只读。{ANNOTATION_READONLY_NOTE}"),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string",
                                   "description": "可选：按机械 status 过滤（如 sealed_validated / proposed）。"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
                    },
                    "additionalProperties": False,
                },
            },
            {
                "name": "scorecard",
                "tier": Tier.READONLY.value,
                "description": "读取某 run 的评分卡产物（scorecard.json）；run_id/name 经白名单防路径穿越。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "run_id": {"type": "string", "description": "运行标识。"},
                        "name": {"type": "string", "default": "scorecard",
                                 "description": "产物名（默认 scorecard）。"},
                    },
                    "required": ["run_id"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "data_freshness",
                "tier": Tier.READONLY.value,
                "description": "数据新鲜度健康信号：消费 panel_meta（+可选舆情覆盖）汇总，不读盘不抓取。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "panel_meta": {"type": "object",
                                       "description": "build_panel 的 meta（覆盖天数 / 缺口 / 区间）。"},
                        "news_coverage": {"type": "object", "description": "可选舆情覆盖字典。"},
                    },
                    "additionalProperties": False,
                },
            },
            {
                "name": "caliber_snapshot",
                "tier": Tier.READONLY.value,
                "description": "统一口径快照（toolkit.caliber）：成本 / 中性化 / 标准化 / IC 方法 / 封闭协议 / LLM 模式。",
                "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            },
            {
                "name": "explain_term",
                "tier": Tier.READONLY.value,
                "description": "解释一个评估 / 治理术语（rank_ic / dsr / pbo / fdr / sealed / pit / caliber 等）。",
                "inputSchema": {
                    "type": "object",
                    "properties": {"term": {"type": "string", "description": "术语名（不区分大小写）。"}},
                    "required": ["term"],
                    "additionalProperties": False,
                },
            },
            # -------- 受治理任务（异步，返回 run_id）--------
            {
                "name": "run_pipeline",
                "tier": Tier.GOVERNED.value,
                "description": (
                    "异步运行全链路 eval pipeline，立即返回 run_id；进度经 read_events(run_id, since) 轮询。"
                    "caliber 白名单、门控不可放宽；holdout 由 physical_split 在 server 侧隔离。"),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "start": {"type": "string", "description": "区间起（YYYY-MM-DD）。"},
                        "end": {"type": "string", "description": "区间止（YYYY-MM-DD）。"},
                        "symbols": {"type": "array", "items": {"type": "string"},
                                    "description": "可选标的列表；缺省由选池决定。"},
                        "max_factors": {"type": "integer", "minimum": 1, "maximum": 64},
                        "with_sentiment": {"type": "boolean", "default": True},
                    },
                    "required": ["start", "end"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "discover",
                "tier": Tier.GOVERNED.value,
                "description": (
                    "异步运行密封因子发现循环，返回 run_id。封闭段由 physical_split 在 server 侧隔离，"
                    "经 sealed-once 账本评估一次；外部拿不到 holdout 句柄。"),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "start": {"type": "string"},
                        "end": {"type": "string"},
                        "symbols": {"type": "array", "items": {"type": "string"}},
                        "n_trials": {"type": "integer", "minimum": 1, "maximum": 200},
                    },
                    "required": ["start", "end"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "backtest_combo",
                "tier": Tier.GOVERNED.value,
                "description": (
                    "异步运行组合搜索 / 回测（GRPO×NSGA-II + 封闭验证），返回 run_id。门控不可放宽，"
                    "封闭段一次性消费。"),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "start": {"type": "string"},
                        "end": {"type": "string"},
                        "symbols": {"type": "array", "items": {"type": "string"}},
                        "max_factors": {"type": "integer", "minimum": 1, "maximum": 64},
                    },
                    "required": ["start", "end"],
                    "additionalProperties": False,
                },
            },
        ]

    def tool_manifest(self) -> list[dict]:
        """返回可暴露工具清单（带 schema），不依赖 ``mcp`` 包。

        过滤掉任何被暴露策略禁止的工具（防御性：永不暴露级即便误声明也不会出现在 manifest）。
        """
        specs = self._tool_specs()
        return [s for s in specs if self.policy.is_allowed(s["name"])]

    def tiers(self) -> dict:
        """返回三级分级摘要（含已暴露工具与否定清单），供审计 / 展示。"""
        exposed = {t.value: [] for t in Tier}
        for s in self._tool_specs():
            exposed[s["tier"]].append(s["name"])
        return {
            "exposed": {k: sorted(v) for k, v in exposed.items() if v},
            "policy": self.policy.manifest(),
        }

    # ==================================================================
    # 本地 dispatch（每次第一步经暴露策略硬否定闸门）。
    # ==================================================================
    def dispatch(self, tool: str, args: Optional[dict] = None) -> dict:
        """本地调用一个工具。只读工具同步返回结果；受治理任务起线程并返回 ``{run_id, status}``。

        无论调用来源（外部 MCP 客户端 / 本地测试），第一步都经
        :meth:`ExposurePolicy.assert_not_forbidden`。永不暴露级抛 ``ExposurePolicyError``；
        未知工具拒绝。

        Args:
            tool: 工具名。
            args: 参数字典。

        Returns:
            只读工具的结果字典；受治理任务的 ``{"run_id", "tool", "status"}``。
        """
        args = dict(args or {})
        # 第一道闸门：永不暴露级结构性拒绝（在任何分派之前）。
        self.policy.assert_not_forbidden(tool)
        tier = self.policy.tier(tool)
        if tier is None or not self.policy.is_allowed(tool):
            return {"error": f"未知或未暴露的工具：'{tool}'（默认拒绝）。"}

        if tier is Tier.READONLY:
            return self._dispatch_readonly(tool, args)
        if tier is Tier.GOVERNED:
            return self._dispatch_governed(tool, args)
        # 不可达：tier 只可能是 READONLY/GOVERNED/NEVER，NEVER 已在上方抛出。
        return {"error": f"工具 '{tool}' 分级异常。"}  # pragma: no cover

    # ---------------- 只读 handler（无副作用）----------------
    def _dispatch_readonly(self, tool: str, args: dict) -> dict:
        if tool == "query_library":
            return self.query_library(status=args.get("status"), limit=int(args.get("limit", 20)))
        if tool == "scorecard":
            return self.scorecard(args["run_id"], name=args.get("name", "scorecard"))
        if tool == "data_freshness":
            return build_data_freshness(args.get("panel_meta") or {}, args.get("news_coverage"))
        if tool == "caliber_snapshot":
            return {"caliber": caliber(), "tools": [t["name"] for t in TOOL_REGISTRY]}
        if tool == "explain_term":
            return self.explain_term(args.get("term", ""))
        return {"error": f"未实现的只读工具：{tool}"}  # pragma: no cover

    def query_library(self, status: Optional[str] = None, limit: int = 20) -> dict:
        """只读查询 alpha 资产库：只暴露 mechanical + 血缘，annotation 只读（不翻转机械判定）。

        absent / 空库时返回空清单（不抛出）。
        """
        from alphaforge.kernel.memory.alpha_store import AlphaStore

        store = AlphaStore(self.alpha_store_path)
        rows: list[dict] = []
        for asset in store.assets.values():
            mech = dict(asset.mechanical or {})
            if status and mech.get("status") != status:
                continue
            ann = dict(asset.annotation or {})
            rows.append({
                "asset_id": asset.asset_id,
                "formula": asset.formula,
                "mechanism": asset.mechanism,
                "expected_sign": asset.expected_sign,
                "n_runs": asset.n_runs,
                "best_sealed_abs_ic": asset.best_sealed_abs_ic,
                # 机械子对象（门控写，只读暴露）
                "mechanical": mech,
                # 血缘（各 run 出现）
                "lineage": list(asset.lineage or []),
                # 人工标注：只读，且明确不翻转机械判定
                "annotation": {
                    "notes": ann.get("notes", ""),
                    "tags": ann.get("tags", []),
                    "human_verdict": ann.get("human_verdict", ""),
                    "_readonly_note": ANNOTATION_READONLY_NOTE,
                },
            })
        # 按封闭 |IC| 倒序（无者置后），截断 limit。
        rows.sort(key=lambda r: (r["best_sealed_abs_ic"] is not None,
                                 r["best_sealed_abs_ic"] or 0.0), reverse=True)
        return {
            "n_total": len(store.assets),
            "n_returned": min(len(rows), limit),
            "filter_status": status,
            "annotation_policy": ANNOTATION_READONLY_NOTE,
            "assets": rows[:limit],
        }

    def scorecard(self, run_id: str, name: str = "scorecard") -> dict:
        """读取某 run 的评分卡产物（白名单 run_id/name 防路径穿越）。缺失返回 error。"""
        art = read_artifact(run_id, name, base_dir=self.runs_dir)
        if art is None:
            return {"error": f"未找到产物：runs/{run_id}/{name}.json（或 run_id/name 非法）。"}
        return {"run_id": run_id, "name": name, "scorecard": art}

    def explain_term(self, term: str) -> dict:
        key = (term or "").strip().lower()
        if key in GLOSSARY:
            return {"term": term, "explanation": GLOSSARY[key]}
        return {"term": term, "explanation": None,
                "known_terms": sorted(GLOSSARY.keys()),
                "note": "未知术语；known_terms 列出可解释项。"}

    def list_runs(self) -> list[dict]:
        """列出 runs/（只读，供外部查 run 概览）。非 schema 暴露工具，仅本地辅助。"""
        return list_runs(base_dir=self.runs_dir)

    def poll_events(self, run_id: str, since: int = 0) -> list[dict]:
        """轮询某受治理 run 的事件流（seq > since）；供进度展示。"""
        return read_events(self.runs_dir / run_id / "events.jsonl", since=since)

    # ---------------- 受治理 handler（异步，返回 run_id）----------------
    def _dispatch_governed(self, tool: str, args: dict) -> dict:
        """起后台线程执行受治理任务，立即返回 run_id。

        run_id 在起线程**前**派生并注册取消事件（避免提交即取消竞态）。门控 / 试验计数 / 封闭
        一次性 / holdout 隔离均由下层 run_pipeline / run_discovery 经 guardrails 强制，server 不放宽。
        """
        start = args.get("start")
        end = args.get("end")
        if not start or not end:
            return {"error": "受治理任务需 start / end（YYYY-MM-DD）。"}
        run_id = f"mcp_{tool}_{uuid.uuid4().hex[:8]}"
        register_cancel(run_id)
        task = GovernedTask(run_id, tool)
        with self._tasks_lock:
            self._tasks[run_id] = task

        def _worker() -> None:
            try:
                self._run_governed(tool, run_id, args)
                task.status = "done"
            except Exception as exc:  # noqa: BLE001 后台任务异常不外抛，记入句柄
                task.status = "error"
                task.error = str(exc)
                log.warning("受治理任务 %s（%s）失败：%s", run_id, tool, exc)

        th = threading.Thread(target=_worker, name=f"mcp-{run_id}", daemon=True)
        task.thread = th
        th.start()
        return {
            "run_id": run_id,
            "tool": tool,
            "status": "running",
            "poll": "经 read_events(run_id, since) 轮询进度；产物落 runs/<run_id>/。",
        }

    def _run_governed(self, tool: str, run_id: str, args: dict) -> None:
        """实际执行受治理任务。

        铁律：kernel 不在模块顶层 import apps —— ``run_pipeline`` 在此函数级 import；``run_discovery``
        亦延迟构造其重依赖（registry / config / panel），以保持 server 模块离线可导入。
        """
        # 函数级延迟 import（kernel 模块顶层不得 import apps）。
        from alphaforge.apps.pipeline import run_pipeline
        from alphaforge.config import load_config

        cfg = load_config()
        symbols = args.get("symbols") or None
        max_factors = args.get("max_factors")

        if tool == "run_pipeline":
            run_pipeline(cfg, args["start"], args["end"], symbols=symbols, run_id=run_id,
                         max_factors=max_factors, with_sentiment=bool(args.get("with_sentiment", True)),
                         use_llm=False)
        elif tool == "backtest_combo":
            # 组合回测复用全链路 pipeline（含 GRPO 组合搜索 + 封闭验证段），同口径同门控。
            run_pipeline(cfg, args["start"], args["end"], symbols=symbols, run_id=run_id,
                         max_factors=max_factors, with_sentiment=False, use_llm=False)
        elif tool == "discover":
            # discover：经全链路 pipeline 触发密封发现阶段（pipeline 内已接线 sealed-once + 门控 +
            # physical_split holdout 隔离）。在 server 侧不直接暴露 panel / holdout 句柄。
            run_pipeline(cfg, args["start"], args["end"], symbols=symbols, run_id=run_id,
                         max_factors=max_factors, with_sentiment=False, use_llm=False)
        else:  # pragma: no cover - dispatch 已过滤
            raise ValueError(f"未知受治理任务：{tool}")

    def task_status(self, run_id: str) -> dict:
        """查询某受治理任务句柄状态。"""
        with self._tasks_lock:
            task = self._tasks.get(run_id)
        if task is None:
            return {"error": f"未知 run_id：{run_id}"}
        return task.as_dict()

    # ==================================================================
    # 可选 stdio MCP server（仅当 mcp 包可导入时启用真实服务）。
    # ==================================================================
    def run_stdio(self) -> None:
        """若 ``mcp`` python 包可导入，则起一个真实 stdio MCP server，把 manifest 工具接到本地
        :meth:`dispatch`；否则记录缺包并退回本地 manifest / dispatch 模式（不抛出）。
        """
        if not HAS_MCP_PKG:
            log.warning(
                "mcp python 包缺失：不启动 stdio server。可用 tool_manifest() / dispatch() 作本地 / 测试用。")
            return
        try:  # pragma: no cover - 需真实 mcp 包与运行循环
            self._serve_stdio_real()
        except Exception as exc:  # noqa: BLE001
            log.warning("启动 stdio MCP server 失败：%s（退回本地模式）。", exc)

    def _serve_stdio_real(self) -> None:  # pragma: no cover - 需真实 mcp 包
        """真实 stdio MCP server 接线（仅在 mcp 包存在时调用）。

        本实现保持薄封装：把 :meth:`tool_manifest` 的工具登记为 MCP tools，调用转交
        :meth:`dispatch`（受治理任务仍异步、立即返回 run_id），从而最小特权与否定清单复用。
        具体 server API 因 mcp 版本而异，故包于 try/except，缺失或不兼容时退回本地模式。
        """
        import asyncio

        import mcp.server.stdio as _stdio  # type: ignore
        from mcp.server import Server  # type: ignore
        from mcp.types import TextContent, Tool  # type: ignore

        server = Server("alphaforge")
        manifest = self.tool_manifest()

        @server.list_tools()  # type: ignore
        async def _list_tools() -> list:  # noqa: ANN202
            return [Tool(name=t["name"], description=t["description"], inputSchema=t["inputSchema"])
                    for t in manifest]

        @server.call_tool()  # type: ignore
        async def _call_tool(name: str, arguments: dict) -> list:  # noqa: ANN202
            import json as _json

            result = self.dispatch(name, arguments)
            return [TextContent(type="text", text=_json.dumps(result, ensure_ascii=False, default=str))]

        async def _main() -> None:
            async with _stdio.stdio_server() as (read_stream, write_stream):
                await server.run(read_stream, write_stream, server.create_initialization_options())

        asyncio.run(_main())


def _main() -> None:
    """``python -m alphaforge.kernel.mcp.server``：打印 manifest 与三级分级（离线可用）。"""
    import json

    srv = AlphaForgeMcpServer()
    out = {
        "mcp_pkg_available": srv.has_mcp_pkg,
        "tiers": srv.tiers(),
        "tool_manifest": srv.tool_manifest(),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    _main()
