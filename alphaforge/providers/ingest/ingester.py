"""可续传分钟线回填调度器（``Ingester``）。

把 symbols × months 展开为工作集，逐 (symbol, month) 经限速器取一枚令牌后调用供应商
``fetch``，成功则写入 MinuteDB 并登记 ``ingest_log``，失败 / 缺口则记账并继续（绝不因单个
(symbol, month) 失败而中断整批）。可续传：``resume=True`` 时跳过已 ``ok`` 的 (symbol, month)。

记账状态（写入 ``ingest_log``）与 :data:`alphaforge.providers.ingest.provider.FETCH_STATUSES`
一致：``ok`` / ``empty`` / ``data_gap`` / ``error`` / ``rate_limited``。``data_gap`` 如实记录，
绝不伪造数据填补。

确定性：给定同一供应商、同一 ``ingested_utc`` 与同一工作集，回填行为可复现。

依赖：MinuteDB（``providers.db.minute_db``，惰性导入以规避导入顺序）、RateLimiter、
core.utils、stdlib、pandas。
"""

from __future__ import annotations

import time
from datetime import date as _date
from typing import Callable, Optional

import pandas as pd

from alphaforge.core.utils import get_logger
from alphaforge.providers.crawlers.infra.rate_limiter import RateLimiter
from alphaforge.providers.ingest.provider import FetchResult, MinuteProvider

log = get_logger("alphaforge.providers.ingest.ingester")

# 瞬时状态：触发退避重试（限速 / 临时错误）。
_TRANSIENT: frozenset[str] = frozenset({"rate_limited", "error"})

# 终态：直接记账不重试（成功 / 区间确无数据 / 供应商缺口）。
_TERMINAL: frozenset[str] = frozenset({"ok", "empty", "data_gap"})


def months(start_month: str, end_month: str) -> list[str]:
    """返回 ``[start_month, end_month]`` 闭区间内逐月 ``"YYYY-MM"`` 列表（含端点）。

    Args:
        start_month: 起始月 ``"YYYY-MM"``。
        end_month: 结束月 ``"YYYY-MM"``（含）。

    Raises:
        ValueError: 月份格式非法或区间逆序。
    """
    sy, sm = _parse_month(start_month)
    ey, em = _parse_month(end_month)
    if (sy, sm) > (ey, em):
        raise ValueError(f"月份区间逆序：{start_month} > {end_month}")
    out: list[str] = []
    y, m = sy, sm
    while (y, m) <= (ey, em):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def _parse_month(s: str) -> tuple[int, int]:
    parts = str(s).strip().split("-")
    if len(parts) != 2:
        raise ValueError(f"月份须为 'YYYY-MM'，收到 {s!r}")
    y, m = int(parts[0]), int(parts[1])
    if not (1 <= m <= 12):
        raise ValueError(f"月份越界：{s!r}")
    return y, m


def _month_bounds(month: str) -> tuple[str, str]:
    """返回某月的首日与末日（``"YYYY-MM-DD"``，闭区间，含端点）。"""
    y, m = _parse_month(month)
    first = _date(y, m, 1)
    if m == 12:
        nxt = _date(y + 1, 1, 1)
    else:
        nxt = _date(y, m + 1, 1)
    last = nxt.fromordinal(nxt.toordinal() - 1)
    return first.isoformat(), last.isoformat()


class Ingester:
    """分钟线回填调度器（可续传 + 限速 + 退避重试 + DATA_GAP 记账）。

    Args:
        db: MinuteDB 实例（须提供 ``write_minute`` / ``ingest_log_set`` / ``ingest_log_get`` /
            ``pending`` / ``stats``）。
        provider: 满足 :class:`MinuteProvider` 协议的供应商。
        rate_limiter: 限速器（None 时构造一个温和默认 qps=3 的限速器）。
        log: 日志器（None 时用模块默认）。
        max_retries: 瞬时失败（rate_limited / error）的最大重试次数。
        backoff_base: 退避基数秒（第 k 次重试睡 ``backoff_base * 2**(k-1)``）。
        sleep: 可注入的睡眠函数（便于离线确定性测试，默认 ``time.sleep``）。
    """

    def __init__(
        self,
        db,
        provider: MinuteProvider,
        rate_limiter: Optional[RateLimiter] = None,
        log=None,
        *,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.db = db
        self.provider = provider
        self.rate_limiter = rate_limiter if rate_limiter is not None else RateLimiter(qps=3.0)
        self.log = log if log is not None else globals()["log"]
        self.max_retries = max(0, int(max_retries))
        self.backoff_base = max(0.0, float(backoff_base))
        self._sleep = sleep

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------
    def backfill(
        self,
        symbols: list[str],
        start_month: str,
        end_month: str,
        *,
        resume: bool = True,
        extended_hours: bool = False,
        on_progress: Optional[Callable[[int, int, str, str, str], None]] = None,
        ingested_utc: Optional[str] = None,
    ) -> dict:
        """回填 ``symbols × [start_month, end_month]`` 的分钟线。

        Args:
            symbols: 标的列表（大小写不敏感，内部归一化为大写）。
            start_month / end_month: ``"YYYY-MM"`` 闭区间。
            resume: 为真时跳过 DB 中已 ``ok`` 的 (symbol, month)，从断点续传。
            extended_hours: 是否附加盘前盘后延长时段。
            on_progress: ``(done, total, symbol, month, status)`` 进度回调（供 CLI / 事件流）。
            ingested_utc: 写入 ``minute`` 的固定摄取时刻（确定性回放用）。

        Returns:
            汇总 dict：``{total, ok, empty, data_gap, error, rate_limited, skipped,
            n_bars, elapsed_buckets}``。其中 ``elapsed_buckets`` 为限速器累计阻塞秒数。
            可续传：再次以相同参数运行将跳过已完成项，新增 ``ok`` 计数为 0。

        本方法绝不因单个 (symbol, month) 失败而抛出；异常被捕获并记为 ``error`` + DATA_GAP 注记。
        """
        syms = _normalize_symbols(symbols)
        mlist = months(start_month, end_month)
        work = [(s, m) for s in syms for m in mlist]
        total = len(work)

        # 可续传：剔除已 ok 的 (symbol, month)。优先用 db.pending（若 DB 实现了它）。
        skip: set[tuple[str, str]] = set()
        if resume and total > 0:
            skip = self._already_done(syms, mlist)

        summary = {
            "total": total,
            "ok": 0, "empty": 0, "data_gap": 0, "error": 0, "rate_limited": 0,
            "skipped": len(skip),
            "n_bars": 0,
            "elapsed_buckets": 0.0,
        }

        done = 0
        for symbol, month in work:
            done += 1
            if (symbol, month) in skip:
                if on_progress is not None:
                    _safe_progress(on_progress, done, total, symbol, month, "skipped")
                continue
            status, n_bars = self._do_one(
                symbol, month, extended_hours=extended_hours, ingested_utc=ingested_utc,
                summary=summary,
            )
            if status in summary:
                summary[status] += 1
            summary["n_bars"] += n_bars
            if on_progress is not None:
                _safe_progress(on_progress, done, total, symbol, month, status)

        summary["elapsed_buckets"] = round(summary["elapsed_buckets"], 6)
        return summary

    # ------------------------------------------------------------------
    # 单 (symbol, month) 处理（含退避重试），绝不抛出
    # ------------------------------------------------------------------
    def _do_one(
        self,
        symbol: str,
        month: str,
        *,
        extended_hours: bool,
        ingested_utc: Optional[str],
        summary: dict,
    ) -> tuple[str, int]:
        m_start, m_end = _month_bounds(month)
        attempt = 0
        last_note = ""
        while True:
            attempt += 1
            # 取一枚令牌（按供应商名分域），累计阻塞秒数。
            try:
                waited = self.rate_limiter.acquire(self.provider.name)
                summary["elapsed_buckets"] += float(waited or 0.0)
            except Exception as exc:  # 限速器异常不应中断回填
                self.log.warning("限速器 acquire 异常 %s/%s: %r", symbol, month, exc)

            result = self._safe_fetch(symbol, m_start, m_end, extended_hours)
            status = result.status
            last_note = result.note

            if status == "ok":
                written = self._write_ok(symbol, month, result, ingested_utc)
                return "ok", written

            if status in ("empty", "data_gap"):
                # 终态：如实记账，绝不伪造。
                self._log_set(symbol, month, status, 0,
                              result.note or ("区间内无数据" if status == "empty"
                                              else "供应商数据缺口（DATA_GAP）"))
                if status == "data_gap":
                    self.log.warning("DATA_GAP %s/%s: %s", symbol, month, result.note)
                return status, 0

            # 瞬时状态（rate_limited / error）：退避重试。
            if status in _TRANSIENT and attempt <= self.max_retries:
                backoff = self.backoff_base * (2 ** (attempt - 1))
                self.log.info("瞬时失败 %s/%s status=%s 第 %d 次重试，退避 %.2fs（%s）",
                              symbol, month, status, attempt, backoff, result.note)
                if backoff > 0:
                    try:
                        self._sleep(backoff)
                    except Exception:  # noqa: BLE001
                        pass
                continue

            # 重试耗尽或非瞬时：记账为对应状态（error / rate_limited），DATA_GAP 注记。
            final_status = status if status in summary else "error"
            self._log_set(symbol, month, final_status, 0,
                          f"重试耗尽（{attempt} 次）：{last_note}")
            self.log.warning("放弃 %s/%s status=%s（%d 次后）：%s",
                             symbol, month, final_status, attempt, last_note)
            return final_status, 0

    def _safe_fetch(self, symbol: str, start: str, end: str,
                    extended_hours: bool) -> FetchResult:
        """调用供应商 ``fetch``，任何异常收敛为 ``error`` FetchResult（绝不抛出）。"""
        try:
            r = self.provider.fetch(symbol, start, end, interval="1min",
                                    extended_hours=extended_hours)
            if not isinstance(r, FetchResult):
                return FetchResult(bars=[], status="error",
                                   note=f"供应商返回非 FetchResult：{type(r)!r}")
            return r
        except Exception as exc:  # noqa: BLE001 — 单点失败必须可恢复
            return FetchResult(bars=[], status="error",
                               note=f"fetch 异常：{type(exc).__name__}: {exc}")

    def _write_ok(self, symbol: str, month: str, result: FetchResult,
                  ingested_utc: Optional[str]) -> int:
        """ok 分支：bar → DataFrame → db.write_minute + ingest_log_set('ok')。

        写入或记账异常被捕获并降级为 error 记账，避免单点失败中断整批。
        """
        try:
            df = _bars_to_df(result.bars, symbol)
            if df.empty:
                # 防御：状态 ok 但无 bar，按 empty 记账。
                self._log_set(symbol, month, "empty", 0, "ok 但 bar 为空，按 empty 记账")
                return 0
            written = int(self.db.write_minute(df, source=self.provider.name,
                                               ingested_utc=ingested_utc))
            self._log_set(symbol, month, "ok", written,
                          result.note or f"{written} bars")
            return written
        except Exception as exc:  # noqa: BLE001
            self.log.warning("写入失败 %s/%s，降级 error：%r", symbol, month, exc)
            self._log_set(symbol, month, "error", 0,
                          f"write_minute 异常：{type(exc).__name__}: {exc}")
            return 0

    # ------------------------------------------------------------------
    # 可续传判定
    # ------------------------------------------------------------------
    def _already_done(self, syms: list[str], mlist: list[str]) -> set[tuple[str, str]]:
        """返回已 ``ok`` 的 (symbol, month) 集合（断点续传跳过集）。

        优先用 ``db.pending(symbols, periods)``（返回"未完成"集合，其补集即已完成）；
        若不可用则回退逐项 ``db.ingest_log_get(symbol, period)``。
        """
        all_work = {(s, m) for s in syms for m in mlist}
        # 优先 pending：未完成集 = pending，已完成 = 全集 − pending。
        pending_fn = getattr(self.db, "pending", None)
        if callable(pending_fn):
            try:
                pend = pending_fn(syms, mlist)
                pend_set = {(str(s).upper(), str(m)) for s, m in pend}
                return {w for w in all_work if w not in pend_set}
            except Exception as exc:  # noqa: BLE001 — pending 失败回退逐项查询
                self.log.info("db.pending 不可用（%r），回退 ingest_log_get 逐项判定", exc)

        done: set[tuple[str, str]] = set()
        get_fn = getattr(self.db, "ingest_log_get", None)
        if not callable(get_fn):
            return done
        for s in syms:
            for m in mlist:
                try:
                    rec = get_fn(s, m)
                except Exception:  # noqa: BLE001
                    rec = None
                if _record_is_ok(rec):
                    done.add((s, m))
        return done

    def _log_set(self, symbol: str, period: str, status: str, n_bars: int,
                 note: str) -> None:
        """登记 ``ingest_log``；记账本身异常不应中断回填。"""
        try:
            self.db.ingest_log_set(symbol, period, status, n_bars, note)
        except Exception as exc:  # noqa: BLE001
            self.log.warning("ingest_log_set 异常 %s/%s status=%s：%r",
                             symbol, period, status, exc)


# ----------------------------------------------------------------------
# 模块级辅助
# ----------------------------------------------------------------------
def _normalize_symbols(symbols: list[str]) -> list[str]:
    """去重 + 大写 + 保序。"""
    seen: set[str] = set()
    out: list[str] = []
    for s in symbols:
        u = str(s).strip().upper()
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _bars_to_df(bars: list[dict], symbol: str) -> pd.DataFrame:
    """bar 字典列表 → DataFrame（统一列契约，附 symbol 列）。

    保留可选列 vwap / trade_count（缺失则不建列）。``ts`` 原样保留为字符串。
    """
    if not bars:
        return pd.DataFrame()
    df = pd.DataFrame(bars)
    df["symbol"] = symbol.upper()
    # 数值列类型规整。
    for col in ("open", "high", "low", "close", "volume", "vwap"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "trade_count" in df.columns:
        df["trade_count"] = pd.to_numeric(df["trade_count"], errors="coerce")
    return df


def _record_is_ok(rec) -> bool:
    """判断 ingest_log_get 返回的记录是否表示该项已成功完成（status == 'ok'）。

    兼容多种返回形态：dict（含 'status'）、具 ``.status`` 属性的对象、(status, ...) 元组、
    或直接是状态字符串。
    """
    if rec is None:
        return False
    if isinstance(rec, dict):
        return str(rec.get("status", "")).lower() == "ok"
    if isinstance(rec, str):
        return rec.lower() == "ok"
    status_attr = getattr(rec, "status", None)
    if status_attr is not None:
        return str(status_attr).lower() == "ok"
    if isinstance(rec, (tuple, list)) and rec:
        return str(rec[0]).lower() == "ok"
    return False


def _safe_progress(cb: Callable, done: int, total: int, symbol: str, month: str,
                   status: str) -> None:
    """调用进度回调；回调异常不应中断回填。"""
    try:
        cb(done, total, symbol, month, status)
    except Exception as exc:  # noqa: BLE001
        log.warning("on_progress 回调异常：%r", exc)
