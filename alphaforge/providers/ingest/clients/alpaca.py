"""Alpaca Market Data v2 分钟线供应商（实现 ``MinuteProvider`` 协议）。

在用户本机以其 API 密钥运行；本沙箱无网络 / 无密钥，故无密钥时 ``available()`` 为 False，
``fetch`` 返回 ``FetchResult(status="data_gap")`` 而不抛出。响应解析拆为纯函数
:func:`_parse_alpaca_bars`，可用内嵌样例离线单测，无需网络。

认证（二选一）：
- 构造参数 ``key_id`` / ``secret``；
- 环境变量 ``ALPACA_API_KEY_ID`` / ``ALPACA_API_SECRET_KEY``。

请求：``GET https://data.alpaca.markets/v2/stocks/{symbol}/bars``，参数
``timeframe=1Min``、``start`` / ``end``（RFC3339）、``adjustment=raw``（原始 / 未复权）、
``feed``、``limit=10000``，经 ``next_page_token`` 分页；请求头
``APCA-API-KEY-ID`` / ``APCA-API-SECRET-KEY``。

数据档位说明：
- 免费档使用 IEX feed（``feed="iex"``）。IEX 仅覆盖 IEX 交易所自身成交，``volume`` 为
  IEX 局部量（非全市场合并量），偏少 / 部分；全市场量需 SIP feed（``feed="sip"``，付费）。
- 历史深度约自 2016 年起。
- bar 时间戳 ``t`` 为 RFC3339 UTC，标注该 bar 的起始时刻；本模块统一转换为美东
  （``America/New_York``）墙钟时间 ``"YYYY-MM-DD HH:MM:SS"``，与下游本地复权口径一致。

``requests`` 在 ``fetch`` 内惰性导入（模块顶层不导入），保证离线 / 无 requests 时仍可 import。
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from alphaforge.core.utils import content_hash, get_logger
from alphaforge.providers.ingest.provider import FetchResult

log = get_logger("alphaforge.providers.ingest.clients.alpaca")

# 美东时区（夏令时自动处理）。
_ET = ZoneInfo("America/New_York")

# 正常交易时段（RTH）：以 bar 起始时刻计 09:30 .. 15:59（含 09:30，不含 16:00）。
_RTH_START_MIN = 9 * 60 + 30   # 09:30
_RTH_END_MIN = 16 * 60         # 16:00（不含）

_BARS_URL = "https://data.alpaca.markets/v2/stocks/{symbol}/bars"
# Alpaca 单次返回上限。
_PAGE_LIMIT = 10000
# 分页安全上限，避免异常响应导致无限循环。
_MAX_PAGES = 10000


def _to_et_wallclock(ts_utc: str) -> Optional[str]:
    """RFC3339 UTC 时间戳 → 美东墙钟 ``"YYYY-MM-DD HH:MM:SS"``。

    Alpaca 的 ``t`` 形如 ``"2018-01-02T14:31:00Z"`` 或含毫秒 / 偏移。无法解析时返回 None。
    """
    s = str(ts_utc).strip()
    if not s:
        return None
    # 规范化：将尾部 Z 转为 +00:00，便于 fromisoformat 解析。
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        # 退路：截到秒再试（处理高精度纳秒等罕见格式）。
        head = str(ts_utc)[:19]
        try:
            dt = datetime.strptime(head, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    et = dt.astimezone(_ET)
    return et.strftime("%Y-%m-%d %H:%M:%S")


def _in_rth(ts_et: str) -> bool:
    """美东墙钟字符串是否落在 RTH（09:30 .. 15:59，以 bar 起始时刻计）。"""
    try:
        hh = int(ts_et[11:13])
        mm = int(ts_et[14:16])
    except (ValueError, IndexError):
        return False
    minute = hh * 60 + mm
    return _RTH_START_MIN <= minute < _RTH_END_MIN


def _parse_alpaca_bars(json_dict: dict, extended_hours: bool) -> list[dict]:
    """纯解析：Alpaca ``/bars`` 响应 JSON → bar 字典列表（原始 / 未复权）。

    输入形如 ``{"bars": [{"t","o","h","l","c","v","vw","n"}, ...], "next_page_token": ...}``。
    ``t``（RFC3339 UTC）转为美东墙钟 ``ts``；非 ``extended_hours`` 时仅保留 RTH bar。
    无网络依赖，可用内嵌样例单测。
    """
    if not isinstance(json_dict, dict):
        return []
    raw_bars = json_dict.get("bars") or []
    out: list[dict] = []
    for b in raw_bars:
        if not isinstance(b, dict):
            continue
        ts = _to_et_wallclock(b.get("t", ""))
        if ts is None:
            continue
        if not extended_hours and not _in_rth(ts):
            continue
        bar: dict = {
            "ts": ts,
            "open": float(b.get("o", 0.0)),
            "high": float(b.get("h", 0.0)),
            "low": float(b.get("l", 0.0)),
            "close": float(b.get("c", 0.0)),
            "volume": float(b.get("v", 0.0)),
        }
        if b.get("vw") is not None:
            bar["vwap"] = float(b["vw"])
        if b.get("n") is not None:
            bar["trade_count"] = int(b["n"])
        out.append(bar)
    return out


def _rfc3339(date_str: str, *, end: bool) -> str:
    """``"YYYY-MM-DD"`` → RFC3339 UTC 区间端点。

    start 取当日 00:00:00Z，end 取当日 23:59:59Z（闭区间含端点日）。Alpaca 的 ``end``
    为闭区间上界，含该秒。
    """
    d = str(date_str)[:10]
    return f"{d}T23:59:59Z" if end else f"{d}T00:00:00Z"


class AlpacaClient:
    """Alpaca Market Data v2 分钟线供应商（实现 ``MinuteProvider`` 协议）。

    Attributes:
        name: 供应商标识 ``"alpaca"``（写入 ingest_log / minute.source）。
        feed: 数据 feed，免费档 ``"iex"``（IEX 局部量），付费档 ``"sip"``（全市场合并量）。
    """

    name: str = "alpaca"

    def __init__(
        self,
        key_id: Optional[str] = None,
        secret: Optional[str] = None,
        feed: str = "iex",
    ) -> None:
        self.key_id = key_id or os.environ.get("ALPACA_API_KEY_ID") or None
        self.secret = secret or os.environ.get("ALPACA_API_SECRET_KEY") or None
        self.feed = feed

    def available(self) -> bool:
        """两个密钥齐备即就绪（不触网，仅检查凭证存在）。"""
        return bool(self.key_id) and bool(self.secret)

    def fetch(
        self,
        symbol: str,
        start: str,
        end: str,
        *,
        interval: str = "1min",
        extended_hours: bool = False,
    ) -> FetchResult:
        if not self.available():
            return FetchResult(
                bars=[], status="data_gap",
                note="alpaca: 缺少 API 密钥（ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY）",
            )

        # requests 惰性导入：模块顶层不依赖，保证离线 / 无 requests 时可 import。
        try:
            import requests
        except ImportError:
            return FetchResult(
                bars=[], status="data_gap",
                note="alpaca: 未安装 requests，无法发起 HTTP 请求",
            )

        url = _BARS_URL.format(symbol=symbol)
        headers = {
            "APCA-API-KEY-ID": self.key_id,
            "APCA-API-SECRET-KEY": self.secret,
            "Accept": "application/json",
        }
        params = {
            "timeframe": "1Min",
            "start": _rfc3339(start, end=False),
            "end": _rfc3339(end, end=True),
            "adjustment": "raw",
            "feed": self.feed,
            "limit": _PAGE_LIMIT,
        }

        all_bars: list[dict] = []
        page_token: Optional[str] = None
        pages = 0
        try:
            while pages < _MAX_PAGES:
                if page_token:
                    params["page_token"] = page_token
                else:
                    params.pop("page_token", None)
                resp = requests.get(url, headers=headers, params=params, timeout=30)
                if resp.status_code == 429:
                    return FetchResult(
                        bars=[], status="rate_limited",
                        note=f"alpaca: HTTP 429 限速（已取 {len(all_bars)} bar）",
                    )
                if resp.status_code != 200:
                    return FetchResult(
                        bars=[], status="error",
                        note=f"alpaca: HTTP {resp.status_code} {resp.text[:200]}",
                    )
                payload = resp.json()
                all_bars.extend(_parse_alpaca_bars(payload, extended_hours))
                page_token = payload.get("next_page_token")
                pages += 1
                if not page_token:
                    break
        except Exception as exc:  # noqa: BLE001 - 收敛一切网络 / 解析异常为 error
            return FetchResult(
                bars=[], status="error",
                note=f"alpaca: 请求异常 {type(exc).__name__}: {exc}",
            )

        if not all_bars:
            return FetchResult(
                bars=[], status="empty",
                note=f"alpaca: 区间内无 bar（{symbol} {start}..{end} feed={self.feed}）",
            )
        raw_hash = content_hash("alpaca", symbol, start, end, self.feed,
                                extended_hours, len(all_bars))
        return FetchResult(
            bars=all_bars, status="ok",
            note=f"alpaca: {len(all_bars)} bar，{pages} 页，feed={self.feed}",
            raw_hash=raw_hash,
        )
