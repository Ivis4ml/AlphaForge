"""Alpha Vantage 分钟线供应商（经注入的 MCP 调用，实现 ``MinuteProvider`` 协议）。

不直接发起 HTTP，而是经注入的 ``mcp_call`` 路由到 Alpha Vantage MCP 的
``TIME_SERIES_INTRADAY`` 端点（在应用内由 kernel 的 McpHost 提供该回调；离线 / 无 host 时
传 None）。响应解析拆为纯函数 :func:`_parse_av_csv`，可用内嵌样例离线单测。

``mcp_call`` 契约：``mcp_call(endpoint: str, params: dict) -> dict | str | None``。
本供应商按日历月把 ``[start, end]`` 切片，对每个月调用一次：

    mcp_call("TIME_SERIES_INTRADAY", {
        "symbol": symbol, "interval": "1min", "month": "YYYY-MM",
        "outputsize": "full", "adjusted": False,
        "datatype": "csv", "extended_hours": extended_hours,
    })

返回的 AV CSV 列：``timestamp,open,high,low,close,volume``，``timestamp`` 已是美东
（``America/New_York``）墙钟时间，无需时区转换；逐月解析后按 ts 升序合并去重。

状态映射：
- ``mcp_call`` 为 None → ``data_gap``（无 MCP host）。
- 响应文本含 AV 付费 / 限速提示（"premium endpoint" / "rate limit"）→ ``rate_limited``。
- 其余有数据 → ``ok``；无数据 → ``empty``。

档位说明（重要）：按月取历史分钟线（``month`` 参数）是 AV **付费端点**。免费 key 调用会
返回付费提示文本（本供应商据此判为 ``rate_limited`` / 在确实无 host 时为 ``data_gap``），
绝不伪造数据。
"""

from __future__ import annotations

import csv
import io
from datetime import date as _date, datetime
from typing import Callable, Optional

from alphaforge.core.utils import content_hash, get_logger
from alphaforge.providers.ingest.provider import FetchResult

log = get_logger("alphaforge.providers.ingest.clients.alpha_vantage")

# RTH：以 bar 起始时刻计 09:30 .. 15:59（含 09:30，不含 16:00）。
_RTH_START_MIN = 9 * 60 + 30
_RTH_END_MIN = 16 * 60

# AV 付费 / 限速提示判定关键词（大小写无关）。
_RATE_LIMIT_MARKERS = (
    "premium endpoint",
    "rate limit",
    "higher api call frequency",
    "thank you for using alpha vantage",  # 免费档限频提示常含此句
)

McpCall = Callable[[str, dict], object]


def _in_rth_min(minute: int) -> bool:
    return _RTH_START_MIN <= minute < _RTH_END_MIN


def _looks_rate_limited(text: str) -> bool:
    """AV 响应文本是否为付费 / 限速提示。"""
    low = text.lower()
    return any(marker in low for marker in _RATE_LIMIT_MARKERS)


def _parse_av_csv(text: str, extended_hours: bool) -> list[dict]:
    """纯解析：AV ``TIME_SERIES_INTRADAY`` CSV → bar 字典列表（原始 / 未复权）。

    CSV 列：``timestamp,open,high,low,close,volume``，``timestamp`` 形如
    ``"2018-01-02 09:31:00"``，已是美东墙钟时间（无需时区转换）。非 ``extended_hours`` 时
    仅保留 RTH bar。无网络依赖，可用内嵌样例单测。

    传入非 CSV（如付费提示文本 / 空串）时返回空列表（状态判定由调用方负责）。
    """
    if not text:
        return []
    out: list[dict] = []
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "timestamp" not in reader.fieldnames:
        return []
    for row in reader:
        ts = (row.get("timestamp") or "").strip()
        if not ts:
            continue
        # 规范化为 "YYYY-MM-DD HH:MM:SS"。
        norm = _normalize_ts(ts)
        if norm is None:
            continue
        try:
            minute = int(norm[11:13]) * 60 + int(norm[14:16])
        except (ValueError, IndexError):
            continue
        if not extended_hours and not _in_rth_min(minute):
            continue
        try:
            bar: dict = {
                "ts": norm,
                "open": float(row.get("open", 0.0)),
                "high": float(row.get("high", 0.0)),
                "low": float(row.get("low", 0.0)),
                "close": float(row.get("close", 0.0)),
                "volume": float(row.get("volume", 0.0)),
            }
        except (TypeError, ValueError):
            continue
        out.append(bar)
    return out


def _normalize_ts(ts: str) -> Optional[str]:
    """把 AV timestamp 规范化为 ``"YYYY-MM-DD HH:MM:SS"``（缺秒则补 :00）。"""
    s = ts.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return None


def _months_in_range(start: str, end: str) -> list[str]:
    """``[start, end]`` 覆盖的日历月列表（``"YYYY-MM"`` 升序，含端点月）。"""
    s = datetime.strptime(str(start)[:10], "%Y-%m-%d").date()
    e = datetime.strptime(str(end)[:10], "%Y-%m-%d").date()
    out: list[str] = []
    y, m = s.year, s.month
    while (y, m) <= (e.year, e.month):
        out.append(f"{y:04d}-{m:02d}")
        if m == 12:
            y, m = y + 1, 1
        else:
            m += 1
    return out


def _within_range(ts: str, start: str, end: str) -> bool:
    """bar 日期是否落在闭区间 ``[start, end]`` 内（按日比较）。"""
    day = ts[:10]
    return str(start)[:10] <= day <= str(end)[:10]


def _coerce_text(resp: object) -> Optional[str]:
    """把 mcp_call 返回（dict / str / None）规约为 CSV 文本。

    - str：直接作为 CSV 文本。
    - dict：尝试常见承载字段（``csv`` / ``data`` / ``text`` / ``content``）；都缺则 None。
    - None：None。
    """
    if resp is None:
        return None
    if isinstance(resp, str):
        return resp
    if isinstance(resp, dict):
        for k in ("csv", "data", "text", "content", "body"):
            v = resp.get(k)
            if isinstance(v, str) and v:
                return v
        # MCP 内容块形如 {"content": [{"type":"text","text": "..."}]}
        content = resp.get("content")
        if isinstance(content, list):
            parts = [c.get("text", "") for c in content
                     if isinstance(c, dict) and isinstance(c.get("text"), str)]
            joined = "\n".join(p for p in parts if p)
            if joined:
                return joined
    return None


class AlphaVantageMcpProvider:
    """Alpha Vantage 付费档分钟线供应商（经注入 MCP 调用，实现 ``MinuteProvider`` 协议）。

    Attributes:
        name: 供应商标识 ``"alpha_vantage"``。
    """

    name: str = "alpha_vantage"

    def __init__(self, mcp_call: Optional[McpCall] = None) -> None:
        self.mcp_call = mcp_call

    def available(self) -> bool:
        """注入了 ``mcp_call`` 即就绪（离线无 host 时为 None → False）。"""
        return self.mcp_call is not None

    def fetch(
        self,
        symbol: str,
        start: str,
        end: str,
        *,
        interval: str = "1min",
        extended_hours: bool = False,
    ) -> FetchResult:
        if self.mcp_call is None:
            return FetchResult(
                bars=[], status="data_gap",
                note="alpha_vantage: 未注入 mcp_call（无 MCP host，离线）",
            )

        try:
            months = _months_in_range(start, end)
        except ValueError as exc:
            return FetchResult(
                bars=[], status="error",
                note=f"alpha_vantage: 日期解析失败 {exc}",
            )
        if not months:
            return FetchResult(
                bars=[], status="error",
                note=f"alpha_vantage: 区间逆序 start={start} > end={end}",
            )

        merged: dict[str, dict] = {}
        n_pages = 0
        for month in months:
            params = {
                "symbol": symbol,
                "interval": "1min",
                "month": month,
                "outputsize": "full",
                "adjusted": False,
                "datatype": "csv",
                "extended_hours": extended_hours,
            }
            try:
                resp = self.mcp_call("TIME_SERIES_INTRADAY", params)
            except Exception as exc:  # noqa: BLE001
                return FetchResult(
                    bars=[], status="error",
                    note=f"alpha_vantage: mcp_call 异常 {type(exc).__name__}: {exc}",
                )
            text = _coerce_text(resp)
            if text is None:
                # 该月无返回；继续其余月（可能为上市前 / 停盘月）。
                continue
            if _looks_rate_limited(text):
                return FetchResult(
                    bars=[], status="rate_limited",
                    note=("alpha_vantage: 命中付费 / 限速提示（按月历史分钟线为付费端点，"
                          f"免费 key 不可用）；month={month}"),
                )
            n_pages += 1
            for bar in _parse_av_csv(text, extended_hours):
                if _within_range(bar["ts"], start, end):
                    merged[bar["ts"]] = bar

        if not merged:
            return FetchResult(
                bars=[], status="empty",
                note=f"alpha_vantage: 区间内无 bar（{symbol} {start}..{end}）",
            )
        bars = [merged[k] for k in sorted(merged)]
        raw_hash = content_hash("alpha_vantage", symbol, start, end,
                                extended_hours, len(bars))
        return FetchResult(
            bars=bars, status="ok",
            note=f"alpha_vantage: {len(bars)} bar，{n_pages}/{len(months)} 月有数据",
            raw_hash=raw_hash,
        )
