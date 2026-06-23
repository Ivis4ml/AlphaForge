"""kernel I/O —— 运行时副作用出口（事件流 / 运行取消标志）。

本子包是 kernel 层中负责文件型副作用的最窄出口。``emit`` 是审计 / 时间线事件追加写入器：
护栏（guardrails）触发、门控判定、口径变更等可追溯事件统一经它写入运行目录下的
``events.jsonl``。事件 sink 存于 thread-local，深层函数无需逐层传参即可 emit；
未设置 sink 时 ``emit`` 静默丢弃，保证不影响主流程。
"""

from __future__ import annotations

from alphaforge.kernel.io.events import (
    EventSink,
    RunCancelled,
    check_cancel,
    clear_cancel,
    emit,
    get_current_run,
    get_sink,
    is_cancelled,
    read_events,
    register_cancel,
    request_cancel,
    set_current_run,
    set_sink,
)

__all__ = [
    "EventSink",
    "RunCancelled",
    "check_cancel",
    "clear_cancel",
    "emit",
    "get_current_run",
    "get_sink",
    "is_cancelled",
    "read_events",
    "register_cancel",
    "request_cancel",
    "set_current_run",
    "set_sink",
]
