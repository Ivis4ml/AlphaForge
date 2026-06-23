"""Sealed-once 一次性消费账本（P0 不变量 2）。

原始代码仅靠单趟控制流隐式保证 "sealed 段只评估一次"：``window_ic`` 本身可被任意次调用，
没有消费标志。本账本把该隐式保证升格为持久、跨进程、不可绕过的结构不变量。

机制：
- 键 = ``content_hash(panel_fingerprint, sealed_window_tuple, card_set_hash)``，由
  ``ledger_key`` 统一计算，保证同一 (面板, 封闭窗, 卡片集) 始终映射同一键。
- 账本以 JSON 文件持久化（路径由调用方传入，如 ``runs/<id>/sealed_ledger.json``）。
- 每次检查前重读文件，故跨进程亦不会重复消费（另一进程已写入的记录立即可见）。
- ``consume`` 首次返回 True 并落账 + 写审计事件；任何重复抛 ``SealedViolation`` 并写
  门控（gate / bad）审计事件。
- 文件级排他锁（``fcntl``，不可用时回落进程内锁）串行化 "读-判-写"，杜绝并发竞态下的
  双消费。

强制点：sealed / holdout 评估只能经 ``sealed_eval_once`` 进入，compute_fn 只在首次执行，
重复即拒绝且不执行 compute_fn —— 第三方技能无法通过重复调用刷取封闭段。
"""

from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, TypeVar

from alphaforge.core.utils import content_hash, read_json, write_json
from alphaforge.kernel.guardrails.errors import SealedViolation
from alphaforge.kernel.io import emit

T = TypeVar("T")

try:  # POSIX 文件锁；Windows / 无 fcntl 平台回落到纯进程内锁。
    import fcntl  # type: ignore

    _HAVE_FCNTL = True
except ImportError:  # pragma: no cover - 平台相关
    fcntl = None  # type: ignore
    _HAVE_FCNTL = False


def ledger_key(panel_fingerprint: str, sealed_window: tuple[str, str], card_set_hash: str) -> str:
    """计算 sealed-once 账本键。

    Args:
        panel_fingerprint: 面板内容指纹（见 protocol.panel_fingerprint）。
        sealed_window: 封闭窗 (lo, hi)，按字符串日期表示。
        card_set_hash: 被评估卡片集合的内容哈希。

    Returns:
        十六进制 sha1 键。
    """
    lo, hi = sealed_window
    return content_hash("sealed-once", panel_fingerprint, [str(lo), str(hi)], card_set_hash)


# 进程内全局锁表：同一文件路径共享一把 RLock，保证同进程多实例也串行化。
_FILE_LOCKS: dict[str, threading.RLock] = {}
_FILE_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _FILE_LOCKS_GUARD:
        lk = _FILE_LOCKS.get(key)
        if lk is None:
            lk = threading.RLock()
            _FILE_LOCKS[key] = lk
        return lk


class SealedOnceLedger:
    """持久、跨进程的一次性消费记录。

    Args:
        path: 账本 JSON 文件路径（如 ``runs/<id>/sealed_ledger.json``）。
        run_id: 可选运行标识，写入审计事件便于聚合。
    """

    def __init__(self, path: str | Path, run_id: Optional[str] = None) -> None:
        self.path = Path(path)
        self.run_id = run_id
        self._proc_lock = _lock_for(self.path)
        # 确保父目录存在，便于首次写入与文件锁创建。
        self.path.parent.mkdir(parents=True, exist_ok=True)

    # ---------- 文件读写（每次操作重读，保证跨进程可见） ----------

    def _read(self) -> dict[str, dict]:
        if not self.path.exists():
            return {}
        try:
            data = read_json(self.path)
        except Exception:  # pragma: no cover - 损坏账本不静默放行
            raise SealedViolation(
                f"sealed-once 账本损坏，无法判定一次性消费状态，安全起见拒绝评估：{self.path}"
            )
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict[str, dict]) -> None:
        write_json(self.path, data)

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        """进程内 RLock + 进程间文件锁，串行化 "读-判-写"。"""
        with self._proc_lock:
            lock_path = self.path.with_suffix(self.path.suffix + ".lock")
            fh = None
            if _HAVE_FCNTL:
                fh = open(lock_path, "w")
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                if fh is not None:
                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    finally:
                        fh.close()

    # ---------- 公共 API ----------

    def was_consumed(self, key: str) -> bool:
        """该键是否已被消费（重读文件，跨进程可见）。"""
        with self._proc_lock:
            return key in self._read()

    def record(self, key: str) -> Optional[dict]:
        """返回该键的消费记录（未消费返回 None）。"""
        with self._proc_lock:
            return self._read().get(key)

    def consume(self, key: str, payload: Optional[dict] = None) -> bool:
        """消费一个封闭键。

        首次：落账（含时间戳与 payload 摘要）+ 写 sealed/info 审计事件，返回 True。
        重复：写 gate/bad 审计事件并抛 ``SealedViolation``（不返回）。

        "读-判-写" 在文件级排他锁内原子完成，故并发或跨进程的二次消费必被拒绝。

        Args:
            key: 由 ``ledger_key`` 计算的封闭键。
            payload: 可选的审计负载摘要（如卡片数、窗口），仅作记录，不参与判定。

        Returns:
            True 表示首次消费成功。

        Raises:
            SealedViolation: 该键此前已被消费。
        """
        with self._exclusive():
            data = self._read()
            if key in data:
                prior = data[key]
                emit(
                    "gate",
                    "sealed-once 重复消费被拒绝",
                    method="SealedOnceLedger.consume",
                    detail=f"封闭键 {key[:12]} 已于 {prior.get('consumed_utc')} 消费，二次评估被结构性拒绝。",
                    metrics={"key": key, "first_consumed_utc": prior.get("consumed_utc")},
                    level="bad",
                )
                raise SealedViolation(
                    f"sealed-once 违规：封闭键 {key} 已被消费（首次 {prior.get('consumed_utc')}），"
                    f"sealed/holdout 段不得二次评估。"
                )
            record = {
                "consumed_utc": datetime.now(timezone.utc).isoformat(),
                "payload": _summarize(payload),
            }
            if self.run_id is not None:
                record["run_id"] = self.run_id
            data[key] = record
            self._write(data)
            emit(
                "info",
                "sealed-once 首次消费已记录",
                method="SealedOnceLedger.consume",
                detail=f"封闭键 {key[:12]} 首次消费并落账。",
                metrics={"key": key, "consumed_utc": record["consumed_utc"]},
                level="good",
            )
            return True


def _summarize(payload: Optional[dict]) -> dict:
    """把 payload 收敛成可 JSON 序列化的浅摘要（避免把整张面板写进账本）。"""
    if not isinstance(payload, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in payload.items():
        if isinstance(v, (str, int, float, bool)) or v is None:
            out[str(k)] = v
        elif isinstance(v, (list, tuple)):
            out[str(k)] = f"<{type(v).__name__} len={len(v)}>"
        else:
            out[str(k)] = f"<{type(v).__name__}>"
    return out


def sealed_eval_once(
    ledger: SealedOnceLedger,
    key: str,
    payload: Optional[dict],
    compute_fn: Callable[[], T],
) -> T:
    """一次性封闭评估包装：仅首次运行 compute_fn，重复即拒绝且不运行。

    先以 ``ledger.consume(key, payload)`` 占用一次性配额（重复将抛 ``SealedViolation``），
    占用成功后才执行 compute_fn 并返回其结果。compute_fn 抛错时记录仍保留（一次性已耗用），
    这是有意为之：封闭段不得因评估实现的偶发失败而重开。

    Args:
        ledger: 一次性账本。
        key: 由 ``ledger_key`` 计算的封闭键。
        payload: 审计负载摘要。
        compute_fn: 真正的封闭评估闭包（无参，返回评估结果）。

    Returns:
        compute_fn 的返回值。

    Raises:
        SealedViolation: 该键已被消费。
    """
    ledger.consume(key, payload)
    return compute_fn()


__all__ = ["SealedOnceLedger", "SealedViolation", "ledger_key", "sealed_eval_once"]
