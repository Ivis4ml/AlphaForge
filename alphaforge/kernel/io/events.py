"""Agent 运行事件流（codex 式时间线的数据来源）。

把流水线 / 搜寻 / 发现的每一步如实写成结构化事件，追加到 runs/<id>/events.jsonl。
前端按 seq 回放，逐步展开"做什么 · 想了什么 · 调用什么方法 · 结果如何"。

设计要点：
- 事件 sink 存于 thread-local，深层函数无需逐层传参即可 emit；多个后台 job 各自独立。
- emit 永不抛出：未设置 sink 时静默丢弃，保证不影响主流程。
- 所有数值经 clean_floats 处理（NaN/inf -> None），便于前端消费。
"""

from __future__ import annotations

import datetime as _dt
import json
import threading
from pathlib import Path

from alphaforge.core.utils import _json_default, clean_floats, get_logger

log = get_logger("alphaforge.kernel.io.events")

_local = threading.local()

# 事件类型（前端据此渲染不同样式）：
#   phase   阶段开始/结束（节标题）
#   think   思考 / 假设 / 推理（thinking 气泡）
#   tool    调用某工具或方法（带 method 名 + 输入）
#   result  方法产出的指标结果
#   gate    门控判定（通过/拒绝 + 原因）
#   artifact 指向一个可交互产物，前端内联渲染
#   info / warn  普通信息 / 警告
KINDS = {"phase", "think", "tool", "result", "gate", "artifact", "info", "warn"}


class EventSink:
    """把事件追加写入单个 run 的 events.jsonl，并维护自增 seq。"""

    def __init__(self, path: str | Path, truncate: bool = True):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        if truncate:
            self._seq = 0
            self.path.write_text("", encoding="utf-8")  # 新 run 截断旧内容
        else:
            self._seq = self._max_seq()  # 续写：从已有最大 seq 继续（中途追问/干预）

    def _max_seq(self) -> int:
        if not self.path.exists():
            return 0
        mx = 0
        with self.path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    mx = max(mx, int(json.loads(line).get("seq", 0)))
                except (json.JSONDecodeError, ValueError, TypeError):
                    continue
        return mx

    def write(self, ev: dict) -> dict:
        with self._lock:
            self._seq += 1
            ev = {"seq": self._seq, "ts": _dt.datetime.now().isoformat(timespec="seconds"), **ev}
            line = json.dumps(clean_floats(ev), ensure_ascii=False, default=_json_default)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
                f.flush()
        return ev


def set_sink(sink: EventSink | None) -> None:
    _local.sink = sink


def get_sink() -> EventSink | None:
    return getattr(_local, "sink", None)


# ---------- 协作式取消（运行管理面板用）----------
# 设计与事件 sink 一致：当前 run 绑定到 thread-local，深层函数无需逐层传参即可在阶段边界
# 检查取消。取消是协作式的：请求只置标志，运行在下一个 check_cancel 检查点安全停止（非强杀）。

class RunCancelled(Exception):
    """运行被用户请求取消（在阶段边界检查点抛出，使流水线安全停止）。"""


_CANCEL_FLAGS: dict[str, threading.Event] = {}
_CANCEL_LOCK = threading.Lock()


def register_cancel(run_id: str) -> threading.Event:
    """为某 run 注册取消事件（须在起线程前调用，避免"提交即取消"竞态）。"""
    with _CANCEL_LOCK:
        ev = _CANCEL_FLAGS.get(run_id)
        if ev is None:
            ev = threading.Event()
            _CANCEL_FLAGS[run_id] = ev
        return ev


def request_cancel(run_id: str) -> bool:
    """请求取消某 run；返回该 run 是否存在取消事件（即是否可取消）。"""
    with _CANCEL_LOCK:
        ev = _CANCEL_FLAGS.get(run_id)
    if ev is None:
        return False
    ev.set()
    return True


def is_cancelled(run_id: str) -> bool:
    with _CANCEL_LOCK:
        ev = _CANCEL_FLAGS.get(run_id)
    return bool(ev and ev.is_set())


def clear_cancel(run_id: str) -> None:
    with _CANCEL_LOCK:
        _CANCEL_FLAGS.pop(run_id, None)


def set_current_run(run_id: str | None) -> None:
    _local.run_id = run_id


def get_current_run() -> str | None:
    return getattr(_local, "run_id", None)


def check_cancel() -> None:
    """阶段边界检查点：若当前 run 被请求取消，emit 一条提示后抛 RunCancelled。

    无绑定 run / 无取消标志时静默返回（与 emit 容错风格一致），故可安全散布于流水线各处。
    """
    rid = get_current_run()
    if not rid or not is_cancelled(rid):
        return
    emit("warn", "收到取消请求，正在安全停止（当前阶段结束后中止）", level="warn")
    raise RunCancelled(rid)


def emit(kind: str, title: str = "", *, phase: str | None = None, method: str | None = None,
         thinking: str | None = None, detail: str | None = None, metrics: dict | None = None,
         artifact: dict | None = None, level: str = "info", worker: int | str | None = None,
         worker_name: str | None = None) -> None:
    """记录一个事件；未设置 sink 时静默丢弃。

    参数：
      kind     事件类型（见 KINDS）。
      title    一句话标题。
      phase    所属阶段名（节标题归组）。
      method   调用的方法/工具名（如 "36组合回测"、"Fama-MacBeth 截面回归"、"claude -p 编辑器"）。
      thinking 思考/假设/推理文本。
      detail   更长的说明。
      metrics  数值结果字典。
      artifact {"type": ..., "ref": ..., ...} 指向可交互产物。
      level    info | good | warn | bad，前端着色用。
    """
    sink = get_sink()
    if sink is None:
        return
    ev = {"kind": kind, "title": title, "level": level}
    if worker is not None:
        ev["worker"] = worker
    if worker_name is not None:
        ev["worker_name"] = worker_name
    if phase is not None:
        ev["phase"] = phase
    if method is not None:
        ev["method"] = method
    if thinking is not None:
        ev["thinking"] = thinking
    if detail is not None:
        ev["detail"] = detail
    if metrics is not None:
        ev["metrics"] = metrics
    if artifact is not None:
        ev["artifact"] = artifact
    try:
        sink.write(ev)
    except Exception as e:  # noqa: BLE001
        log.debug("事件写入失败（忽略）：%s", e)


def read_events(path: str | Path, since: int = 0) -> list[dict]:
    """读取 events.jsonl 中 seq > since 的事件（供 API 增量轮询，兼容回放与在途）。"""
    p = Path(path)
    if not p.exists():
        return []
    out = []
    with p.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("seq", 0) > since:
                out.append(ev)
    return out
