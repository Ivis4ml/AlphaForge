"""Polygon.io 聚合（aggregates）分钟线供应商（实现 ``MinuteProvider`` 协议）。

在用户本机以其 API 密钥运行；本沙箱无网络 / 无密钥，故无密钥时 ``available()`` 为 False，
``fetch`` 返回 ``FetchResult(status="data_gap")`` 而不抛出。响应解析拆为纯函数
:func:`_parse_polygon_aggs` 与 :func:`_parse_flatfile_csv`，可用内嵌样例离线单测。

认证：构造参数 ``api_key`` 或环境变量 ``POLYGON_API_KEY``。

REST 请求（按区间增量取）：
``GET https://api.polygon.io/v2/aggs/ticker/{symbol}/range/1/minute/{start}/{end}``，参数
``adjusted=false``（原始 / 未复权）、``sort=asc``、``limit=50000``、``apiKey``，经 ``next_url``
分页（``next_url`` 已含游标，仅需补 ``apiKey``）。

聚合结果 ``results`` 形如 ``[{"t","o","h","l","c","v","vw","n"}, ...]``：``t`` 为毫秒级
Unix epoch（UTC），转为美东（``America/New_York``）墙钟 ``"YYYY-MM-DD HH:MM:SS"``；非
``extended_hours`` 时仅保留 RTH bar。

批量回填推荐路径（Flat Files / S3）：
- 大规模历史回填首选 Polygon 的 **flat files**（S3 桶 ``s3://flatfiles``），按日打包，单次
  下载一整天全市场 1min 聚合，远比逐 symbol REST 高效且不计入 REST 限速。
- 路径约定：``s3://flatfiles/us_stocks_sip/minute_aggs_v1/{YYYY}/{MM}/{YYYY-MM-DD}.csv.gz``。
- 访问方式：boto3 客户端，``endpoint_url="https://files.polygon.io"``，凭证为 Polygon 控制台
  签发的 S3 Access Key ID / Secret（不同于 REST 的 apiKey）。
- 本模块提供 :meth:`PolygonClient.fetch_flatfile_day` 作为该路径的入口；CSV 行解析见纯函数
  :func:`_parse_flatfile_csv`（已就绪、可离线单测）。S3 下载本身经可选 boto3 + 凭证守卫，
  缺失时降级为带说明的 ``data_gap``，绝不抛出。

``requests`` / ``boto3`` 均在方法内惰性导入（模块顶层不导入），保证离线可 import。
"""

from __future__ import annotations

import csv
import gzip
import io
import os
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from alphaforge.core.utils import content_hash, get_logger
from alphaforge.providers.ingest.provider import FetchResult

log = get_logger("alphaforge.providers.ingest.clients.polygon")

_ET = ZoneInfo("America/New_York")

# RTH：以 bar 起始时刻计 09:30 .. 15:59（含 09:30，不含 16:00）。
_RTH_START_MIN = 9 * 60 + 30
_RTH_END_MIN = 16 * 60

_AGGS_URL = (
    "https://api.polygon.io/v2/aggs/ticker/{symbol}/range/1/minute/{start}/{end}"
)
_PAGE_LIMIT = 50000
_MAX_PAGES = 10000

# Flat Files（S3）批量回填约定。
_FLATFILE_ENDPOINT = "https://files.polygon.io"
_FLATFILE_BUCKET = "flatfiles"
_FLATFILE_KEY_TMPL = "us_stocks_sip/minute_aggs_v1/{yyyy}/{mm}/{date}.csv.gz"


def _ms_to_et_wallclock(ms_epoch) -> Optional[str]:
    """毫秒级 Unix epoch（UTC）→ 美东墙钟 ``"YYYY-MM-DD HH:MM:SS"``。"""
    try:
        ms = int(ms_epoch)
    except (TypeError, ValueError):
        return None
    dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).astimezone(_ET)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _in_rth(ts_et: str) -> bool:
    try:
        hh = int(ts_et[11:13])
        mm = int(ts_et[14:16])
    except (ValueError, IndexError):
        return False
    minute = hh * 60 + mm
    return _RTH_START_MIN <= minute < _RTH_END_MIN


def _parse_polygon_aggs(json_dict: dict, extended_hours: bool) -> list[dict]:
    """纯解析：Polygon aggregates 响应 JSON → bar 字典列表（原始 / 未复权）。

    输入形如 ``{"results": [{"t","o","h","l","c","v","vw","n"}, ...], "next_url": ...}``。
    ``t``（ms epoch UTC）转美东墙钟 ``ts``；非 ``extended_hours`` 时仅保留 RTH bar。
    无网络依赖，可用内嵌样例单测。
    """
    if not isinstance(json_dict, dict):
        return []
    results = json_dict.get("results") or []
    out: list[dict] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        ts = _ms_to_et_wallclock(r.get("t"))
        if ts is None:
            continue
        if not extended_hours and not _in_rth(ts):
            continue
        bar: dict = {
            "ts": ts,
            "open": float(r.get("o", 0.0)),
            "high": float(r.get("h", 0.0)),
            "low": float(r.get("l", 0.0)),
            "close": float(r.get("c", 0.0)),
            "volume": float(r.get("v", 0.0)),
        }
        if r.get("vw") is not None:
            bar["vwap"] = float(r["vw"])
        if r.get("n") is not None:
            bar["trade_count"] = int(r["n"])
        out.append(bar)
    return out


def _parse_flatfile_csv(text: str, extended_hours: bool,
                        symbol: Optional[str] = None) -> list[dict]:
    """纯解析：Polygon flat-file 每日 1min 聚合 CSV → bar 字典列表（原始 / 未复权）。

    Flat-file 列：``ticker,volume,open,close,high,low,window_start,transactions``，其中
    ``window_start`` 为纳秒级 Unix epoch（UTC）。当传入 ``symbol`` 时仅保留该 ticker 的行
    （flat file 为全市场，一天一文件）。非 ``extended_hours`` 时仅保留 RTH bar。

    无网络依赖（直接喂解压后的文本即可），可用内嵌样例单测。
    """
    out: list[dict] = []
    if not text:
        return out
    want = symbol.upper() if symbol else None
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        ticker = (row.get("ticker") or "").strip().upper()
        if want is not None and ticker != want:
            continue
        ws = row.get("window_start")
        ts = _ns_to_et_wallclock(ws)
        if ts is None:
            continue
        if not extended_hours and not _in_rth(ts):
            continue
        try:
            bar: dict = {
                "ts": ts,
                "open": float(row.get("open", 0.0)),
                "high": float(row.get("high", 0.0)),
                "low": float(row.get("low", 0.0)),
                "close": float(row.get("close", 0.0)),
                "volume": float(row.get("volume", 0.0)),
            }
        except (TypeError, ValueError):
            continue
        if row.get("transactions"):
            try:
                bar["trade_count"] = int(float(row["transactions"]))
            except (TypeError, ValueError):
                pass
        out.append(bar)
    return out


def _ns_to_et_wallclock(ns_epoch) -> Optional[str]:
    """纳秒级 Unix epoch（UTC）→ 美东墙钟 ``"YYYY-MM-DD HH:MM:SS"``。"""
    try:
        ns = int(ns_epoch)
    except (TypeError, ValueError):
        return None
    dt = datetime.fromtimestamp(ns / 1_000_000_000.0, tz=timezone.utc).astimezone(_ET)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


class PolygonClient:
    """Polygon.io 分钟线供应商（实现 ``MinuteProvider`` 协议）。

    Attributes:
        name: 供应商标识 ``"polygon"``。
        api_key: REST apiKey（与 flat-file 的 S3 凭证不同）。
    """

    name: str = "polygon"

    def __init__(self, api_key: Optional[str] = None) -> None:
        self.api_key = api_key or os.environ.get("POLYGON_API_KEY") or None

    def available(self) -> bool:
        """apiKey 存在即就绪（不触网）。"""
        return bool(self.api_key)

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
                note="polygon: 缺少 API 密钥（POLYGON_API_KEY）",
            )

        try:
            import requests
        except ImportError:
            return FetchResult(
                bars=[], status="data_gap",
                note="polygon: 未安装 requests，无法发起 HTTP 请求",
            )

        url: Optional[str] = _AGGS_URL.format(
            symbol=symbol, start=str(start)[:10], end=str(end)[:10]
        )
        base_params = {
            "adjusted": "false",
            "sort": "asc",
            "limit": _PAGE_LIMIT,
            "apiKey": self.api_key,
        }
        all_bars: list[dict] = []
        pages = 0
        try:
            while url and pages < _MAX_PAGES:
                # 首页带查询参数；分页 next_url 已含游标，仅补 apiKey。
                if pages == 0:
                    resp = requests.get(url, params=base_params, timeout=30)
                else:
                    resp = requests.get(url, params={"apiKey": self.api_key}, timeout=30)
                if resp.status_code == 429:
                    return FetchResult(
                        bars=[], status="rate_limited",
                        note=f"polygon: HTTP 429 限速（已取 {len(all_bars)} bar）",
                    )
                if resp.status_code != 200:
                    return FetchResult(
                        bars=[], status="error",
                        note=f"polygon: HTTP {resp.status_code} {resp.text[:200]}",
                    )
                payload = resp.json()
                all_bars.extend(_parse_polygon_aggs(payload, extended_hours))
                url = payload.get("next_url")
                pages += 1
        except Exception as exc:  # noqa: BLE001
            return FetchResult(
                bars=[], status="error",
                note=f"polygon: 请求异常 {type(exc).__name__}: {exc}",
            )

        if not all_bars:
            return FetchResult(
                bars=[], status="empty",
                note=f"polygon: 区间内无 bar（{symbol} {start}..{end}）",
            )
        raw_hash = content_hash("polygon", symbol, start, end,
                                extended_hours, len(all_bars))
        return FetchResult(
            bars=all_bars, status="ok",
            note=f"polygon: {len(all_bars)} bar，{pages} 页",
            raw_hash=raw_hash,
        )

    # ------------------------------------------------------------------
    # 批量回填：Flat Files（S3）路径
    # ------------------------------------------------------------------
    def fetch_flatfile_day(
        self,
        date: str,
        *,
        symbol: Optional[str] = None,
        extended_hours: bool = False,
        s3_access_key_id: Optional[str] = None,
        s3_secret_access_key: Optional[str] = None,
    ) -> FetchResult:
        """从 Polygon flat files（S3）拉取某一天的全市场（或单 symbol）1min 聚合。

        这是大规模历史回填的推荐路径：单次下载一整天打包文件，远比逐 symbol REST 高效，
        且不计入 REST 限速。``date`` 形如 ``"YYYY-MM-DD"``。

        凭证为 Polygon 控制台签发的 S3 Access Key（参数优先，其次环境变量
        ``POLYGON_S3_ACCESS_KEY_ID`` / ``POLYGON_S3_SECRET_ACCESS_KEY``），区别于 REST apiKey。

        boto3 缺失或凭证缺失时降级为带说明的 ``data_gap``（绝不抛出）；下载 / 解压 / 解析任何
        异常收敛为 ``error``。CSV 解析复用纯函数 :func:`_parse_flatfile_csv`。
        """
        d = str(date)[:10]
        ak = s3_access_key_id or os.environ.get("POLYGON_S3_ACCESS_KEY_ID") or None
        sk = (s3_secret_access_key
              or os.environ.get("POLYGON_S3_SECRET_ACCESS_KEY") or None)
        if not ak or not sk:
            return FetchResult(
                bars=[], status="data_gap",
                note=("polygon flatfile: 缺少 S3 凭证（POLYGON_S3_ACCESS_KEY_ID / "
                      "POLYGON_S3_SECRET_ACCESS_KEY）"),
            )
        try:
            import boto3  # noqa: F401
        except ImportError:
            return FetchResult(
                bars=[], status="data_gap",
                note="polygon flatfile: 未安装 boto3，无法访问 S3 flat files",
            )

        key = _FLATFILE_KEY_TMPL.format(yyyy=d[:4], mm=d[5:7], date=d)
        try:
            session = boto3.Session(
                aws_access_key_id=ak, aws_secret_access_key=sk,
            )
            s3 = session.client("s3", endpoint_url=_FLATFILE_ENDPOINT)
            obj = s3.get_object(Bucket=_FLATFILE_BUCKET, Key=key)
            raw_gz = obj["Body"].read()
            text = gzip.decompress(raw_gz).decode("utf-8")
        except Exception as exc:  # noqa: BLE001
            return FetchResult(
                bars=[], status="error",
                note=f"polygon flatfile: S3 取数失败 {type(exc).__name__}: {exc}",
            )

        bars = _parse_flatfile_csv(text, extended_hours, symbol=symbol)
        if not bars:
            return FetchResult(
                bars=[], status="empty",
                note=f"polygon flatfile: {d} 无 bar（symbol={symbol}）",
            )
        raw_hash = content_hash("polygon_flatfile", d, symbol or "*",
                                extended_hours, len(bars))
        return FetchResult(
            bars=bars, status="ok",
            note=f"polygon flatfile: {d} {len(bars)} bar（symbol={symbol or '*'}）",
            raw_hash=raw_hash,
        )
