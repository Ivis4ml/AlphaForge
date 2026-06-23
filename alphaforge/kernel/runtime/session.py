"""研究会话（ResearchSession）：自主研究循环的统一入口。

这是流水线 / MCP server / skills 调用 ReAct 自主循环的认可入口。它把运行的副作用上下文集中
装配在一处：

- 事件 sink：把每步思考 / 工具调用 / 结果如实写入 ``runs/<run_id>/events.jsonl``（时间线数据源）。
- 当前 run 绑定：经 thread-local 暴露 run_id，使深层函数无需逐层传参即可在阶段边界协作式取消。
- 可选护栏上下文：构造 :class:`GuardrailContext`（含 run_id 与 ``sealed_ledger.jsonl`` 物理账本），
  供需要封闭协议（封闭段仅评一次）的下游显式取用；不需要时按需创建，不影响 ReAct 主循环。

``run_react`` 自身也会装配 sink 与 run 绑定（保证它可被独立调用）；本会话提前装配同一套上下文，
使外层（如 MCP server）在调用前即可注册取消标志、读事件流，且 run_id 一致。
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Any, Optional

from alphaforge.config import AppConfig
from alphaforge.kernel import io as events
from alphaforge.kernel.runtime.artifacts import RUNS_DIR


class ResearchSession:
    """自主研究循环的会话封装：装配事件 sink / run 绑定 / 可选护栏上下文。

    Args:
        cfg: 运行配置（AppConfig）。
        run_id: 运行标识；None 时自动生成 ``react_YYYYmmdd_HHMMSS``。
        with_guardrail: 是否构造护栏上下文（封闭协议物理账本）。默认 False（单票 ReAct 不强制封闭）。
        base_dir: 运行目录根；None 时用默认 ``runs/``（便于测试隔离）。
    """

    def __init__(self, cfg: AppConfig, run_id: Optional[str] = None, *,
                 with_guardrail: bool = False, base_dir: str | Path | None = None) -> None:
        self.cfg = cfg
        self.run_id = run_id or f"react_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        self._base = Path(base_dir) if base_dir is not None else RUNS_DIR
        self.run_dir = self._base / self.run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.events_path = self.run_dir / "events.jsonl"
        self.sink: events.EventSink | None = None
        self.guardrail: Any | None = None
        self._with_guardrail = with_guardrail

    # ---- 上下文装配 ----
    def setup(self, truncate: bool = True) -> "ResearchSession":
        """装配事件 sink、绑定当前 run，并按需构造护栏上下文。返回 self 以便链式调用。"""
        self.sink = events.EventSink(self.events_path, truncate=truncate)
        events.set_sink(self.sink)
        events.set_current_run(self.run_id)
        if self._with_guardrail and self.guardrail is None:
            self.guardrail = self._build_guardrail()
        return self

    def _build_guardrail(self) -> Any | None:
        """构造护栏上下文（run_id + sealed_ledger 物理账本 + 事件 sink）。失败则返回 None（不阻断 ReAct）。"""
        try:
            from alphaforge.kernel.guardrails import GuardrailContext, SealedOnceLedger

            ledger = SealedOnceLedger(self.run_dir / "sealed_ledger.jsonl", run_id=self.run_id)
            return GuardrailContext(run_id=self.run_id, ledger=ledger, sink=self.sink)
        except Exception:  # noqa: BLE001
            return None

    def teardown(self) -> None:
        """清理 thread-local（sink / current_run），避免线程复用时残留。"""
        events.set_sink(None)
        events.set_current_run(None)

    # ---- 认可入口 ----
    def start_react(self, symbol: str, task: str, start: str, end: str,
                    use_llm: bool = True, model: str | None = None, max_steps: int = 9) -> str:
        """启动自主 ReAct 研究循环，委派给 :func:`run_react`（沿用本会话的 run_id 与上下文）。

        Returns:
            run_id（产物落在 ``runs/<run_id>/``）。
        """
        from alphaforge.kernel.runtime.react_agent import run_react

        if self.sink is None:
            self.setup()
        return run_react(self.cfg, symbol=symbol, task=task, start=start, end=end,
                         run_id=self.run_id, use_llm=use_llm, model=model, max_steps=max_steps)

    def continue_react(self, instruction: str, use_llm: bool = True,
                       model: str | None = None, max_steps: int = 6) -> str:
        """对本会话已有运行追加用户指令并续跑，委派给 :func:`continue_react`。"""
        from alphaforge.kernel.runtime.react_agent import continue_react

        if self.sink is None:
            self.setup(truncate=False)
        return continue_react(self.cfg, self.run_id, instruction, use_llm=use_llm,
                              model=model, max_steps=max_steps)

    # ---- 上下文管理器协议 ----
    def __enter__(self) -> "ResearchSession":
        return self.setup()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.teardown()


def start_react(cfg: AppConfig, symbol: str, task: str, start: str, end: str,
                run_id: str | None = None, use_llm: bool = True, model: str | None = None,
                max_steps: int = 9, *, with_guardrail: bool = False,
                base_dir: str | Path | None = None) -> str:
    """模块级便捷入口：构造 :class:`ResearchSession` 并启动 ReAct 循环，返回 run_id。"""
    session = ResearchSession(cfg, run_id, with_guardrail=with_guardrail, base_dir=base_dir)
    with session:
        return session.start_react(symbol, task, start, end, use_llm=use_llm, model=model, max_steps=max_steps)
