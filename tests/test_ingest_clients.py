"""分钟线供应商客户端的离线单测（无网络 / 无密钥）。

覆盖：
- 三个响应解析纯函数（Alpaca / Polygon / Alpha Vantage）的 ET 时区转换、RTH 过滤、
  extended_hours、可选字段、DST 边界、Polygon flat-file CSV 行解析。
- 无密钥 / 无 host 时各客户端 ``available()`` 为 False、``fetch`` 返回 ``data_gap`` 且不抛出。
- ``make_provider`` 工厂分派与未知名报错。
- AV 付费 / 限速提示文本判定为 ``rate_limited``；注入式 mcp_call 走通解析合并。

所有用例使用内嵌样例 payload，不发起任何网络请求。
"""

from __future__ import annotations

import gzip
import io

import pytest

from alphaforge.providers.ingest.clients import (
    AlphaVantageMcpProvider,
    AlpacaClient,
    PolygonClient,
    make_provider,
)
from alphaforge.providers.ingest.clients.alpaca import _parse_alpaca_bars
from alphaforge.providers.ingest.clients.alpha_vantage import (
    _looks_rate_limited,
    _months_in_range,
    _parse_av_csv,
)
from alphaforge.providers.ingest.clients.polygon import (
    _parse_flatfile_csv,
    _parse_polygon_aggs,
)
from alphaforge.providers.ingest.provider import FetchResult, MockProvider


# ----------------------------------------------------------------------
# Alpaca 解析
# ----------------------------------------------------------------------
def test_parse_alpaca_bars_et_conversion_and_fields():
    # 2018-01-02 是冬令时（EST = UTC-5）：14:31Z -> 09:31 ET。
    payload = {
        "bars": [
            {"t": "2018-01-02T14:31:00Z", "o": 1, "h": 2, "l": 0.5,
             "c": 1.5, "v": 1000, "vw": 1.4, "n": 10},
        ]
    }
    bars = _parse_alpaca_bars(payload, extended_hours=False)
    assert len(bars) == 1
    bar = bars[0]
    assert bar["ts"] == "2018-01-02 09:31:00"
    assert bar["open"] == 1.0 and bar["high"] == 2.0
    assert bar["low"] == 0.5 and bar["close"] == 1.5
    assert bar["volume"] == 1000.0
    assert bar["vwap"] == 1.4
    assert bar["trade_count"] == 10


def test_parse_alpaca_bars_dst_summer():
    # 2018-07-02 是夏令时（EDT = UTC-4）：13:31Z -> 09:31 ET。
    payload = {"bars": [{"t": "2018-07-02T13:31:00Z", "o": 1, "h": 1,
                         "l": 1, "c": 1, "v": 1}]}
    bars = _parse_alpaca_bars(payload, extended_hours=False)
    assert bars[0]["ts"] == "2018-07-02 09:31:00"


def test_parse_alpaca_bars_rth_filter_excludes_premarket():
    # 13:00Z = 08:00 ET（盘前），RTH 模式应剔除。
    payload = {
        "bars": [
            {"t": "2018-01-02T13:00:00Z", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},
            {"t": "2018-01-02T14:31:00Z", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},
        ]
    }
    rth = _parse_alpaca_bars(payload, extended_hours=False)
    assert [b["ts"] for b in rth] == ["2018-01-02 09:31:00"]
    ext = _parse_alpaca_bars(payload, extended_hours=True)
    assert len(ext) == 2


def test_parse_alpaca_bars_rth_boundary():
    # 09:30 含、16:00 不含（以 bar 起始时刻计）。
    payload = {
        "bars": [
            {"t": "2018-01-02T14:30:00Z", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},  # 09:30 含
            {"t": "2018-01-02T20:59:00Z", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},  # 15:59 含
            {"t": "2018-01-02T21:00:00Z", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},  # 16:00 不含
        ]
    }
    bars = _parse_alpaca_bars(payload, extended_hours=False)
    assert [b["ts"][11:] for b in bars] == ["09:30:00", "15:59:00"]


def test_parse_alpaca_bars_optional_fields_absent():
    payload = {"bars": [{"t": "2018-01-02T14:31:00Z", "o": 1, "h": 1,
                         "l": 1, "c": 1, "v": 1}]}
    bar = _parse_alpaca_bars(payload, extended_hours=False)[0]
    assert "vwap" not in bar and "trade_count" not in bar


def test_parse_alpaca_bars_empty_and_malformed():
    assert _parse_alpaca_bars({}, False) == []
    assert _parse_alpaca_bars({"bars": None}, False) == []
    assert _parse_alpaca_bars({"bars": [{"t": "bad-ts", "o": 1}]}, False) == []
    assert _parse_alpaca_bars("not a dict", False) == []  # type: ignore[arg-type]


# ----------------------------------------------------------------------
# Polygon 解析
# ----------------------------------------------------------------------
def test_parse_polygon_aggs_ms_epoch_to_et():
    # 1514903460000 ms = 2018-01-02T14:31:00Z -> 09:31 ET。
    payload = {"results": [{"t": 1514903460000, "o": 1, "h": 2, "l": 0.5,
                            "c": 1.5, "v": 1000, "vw": 1.4, "n": 10}]}
    bar = _parse_polygon_aggs(payload, extended_hours=False)[0]
    assert bar["ts"] == "2018-01-02 09:31:00"
    assert bar["vwap"] == 1.4 and bar["trade_count"] == 10


def test_parse_polygon_aggs_rth_filter():
    # 1514894400000 ms = 2018-01-02T12:00:00Z = 07:00 ET（盘前）。
    payload = {
        "results": [
            {"t": 1514894400000, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},
            {"t": 1514903460000, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},
        ]
    }
    assert len(_parse_polygon_aggs(payload, extended_hours=False)) == 1
    assert len(_parse_polygon_aggs(payload, extended_hours=True)) == 2


def test_parse_polygon_aggs_empty_and_malformed():
    assert _parse_polygon_aggs({}, False) == []
    assert _parse_polygon_aggs({"results": None}, False) == []
    assert _parse_polygon_aggs("nope", False) == []  # type: ignore[arg-type]


def test_parse_flatfile_csv_basic():
    # window_start 为纳秒 epoch：1514903460000000000 = 2018-01-02T14:31:00Z = 09:31 ET。
    text = (
        "ticker,volume,open,close,high,low,window_start,transactions\n"
        "AAPL,1000,1,1.5,2,0.5,1514903460000000000,10\n"
        "MSFT,2000,3,3.5,4,2.5,1514903460000000000,20\n"
    )
    all_bars = _parse_flatfile_csv(text, extended_hours=False)
    assert len(all_bars) == 2
    only_aapl = _parse_flatfile_csv(text, extended_hours=False, symbol="aapl")
    assert len(only_aapl) == 1
    bar = only_aapl[0]
    assert bar["ts"] == "2018-01-02 09:31:00"
    assert bar["open"] == 1.0 and bar["close"] == 1.5
    assert bar["high"] == 2.0 and bar["low"] == 0.5
    assert bar["volume"] == 1000.0 and bar["trade_count"] == 10


def test_parse_flatfile_csv_rth_filter():
    # 07:00 ET 盘前行：1514894400000000000 ns = 12:00Z = 07:00 ET。
    text = (
        "ticker,volume,open,close,high,low,window_start,transactions\n"
        "AAPL,1,1,1,1,1,1514894400000000000,1\n"
    )
    assert _parse_flatfile_csv(text, extended_hours=False) == []
    assert len(_parse_flatfile_csv(text, extended_hours=True)) == 1


def test_parse_flatfile_csv_empty():
    assert _parse_flatfile_csv("", False) == []


# ----------------------------------------------------------------------
# Alpha Vantage 解析
# ----------------------------------------------------------------------
def test_parse_av_csv_already_et():
    text = (
        "timestamp,open,high,low,close,volume\n"
        "2018-01-02 09:31:00,1,2,0.5,1.5,1000\n"
    )
    bar = _parse_av_csv(text, extended_hours=False)[0]
    assert bar["ts"] == "2018-01-02 09:31:00"
    assert bar["open"] == 1.0 and bar["volume"] == 1000.0
    # AV CSV 无 vwap / trade_count。
    assert "vwap" not in bar and "trade_count" not in bar


def test_parse_av_csv_rth_filter():
    text = (
        "timestamp,open,high,low,close,volume\n"
        "2018-01-02 08:00:00,1,1,1,1,1\n"   # 盘前
        "2018-01-02 09:31:00,1,1,1,1,1\n"   # RTH
        "2018-01-02 16:00:00,1,1,1,1,1\n"   # 16:00 不含
    )
    rth = _parse_av_csv(text, extended_hours=False)
    assert [b["ts"][11:] for b in rth] == ["09:31:00"]
    assert len(_parse_av_csv(text, extended_hours=True)) == 3


def test_parse_av_csv_minute_only_timestamp():
    text = "timestamp,open,high,low,close,volume\n2018-01-02 09:31,1,1,1,1,1\n"
    bar = _parse_av_csv(text, extended_hours=False)[0]
    assert bar["ts"] == "2018-01-02 09:31:00"


def test_parse_av_csv_non_csv_returns_empty():
    # 付费提示文本不是 CSV。
    assert _parse_av_csv("This is a premium endpoint", False) == []
    assert _parse_av_csv("", False) == []


def test_av_rate_limit_marker_detection():
    assert _looks_rate_limited("This is a premium endpoint. Please subscribe.")
    assert _looks_rate_limited("Our standard API rate limit is 25 requests per day")
    assert not _looks_rate_limited("timestamp,open,high,low,close,volume")


def test_months_in_range():
    assert _months_in_range("2018-01-15", "2018-03-02") == [
        "2018-01", "2018-02", "2018-03",
    ]
    assert _months_in_range("2018-12-20", "2019-01-10") == ["2018-12", "2019-01"]
    assert _months_in_range("2018-05-01", "2018-05-31") == ["2018-05"]


# ----------------------------------------------------------------------
# 无密钥 / 无 host 客户端：data_gap，绝不抛出
# ----------------------------------------------------------------------
def test_alpaca_no_keys_data_gap(monkeypatch):
    monkeypatch.delenv("ALPACA_API_KEY_ID", raising=False)
    monkeypatch.delenv("ALPACA_API_SECRET_KEY", raising=False)
    c = AlpacaClient()
    assert c.available() is False
    r = c.fetch("AAPL", "2018-01-02", "2018-01-03")
    assert isinstance(r, FetchResult) and r.status == "data_gap"


def test_alpaca_available_with_keys():
    c = AlpacaClient(key_id="k", secret="s")
    assert c.available() is True


def test_polygon_no_key_data_gap(monkeypatch):
    monkeypatch.delenv("POLYGON_API_KEY", raising=False)
    c = PolygonClient()
    assert c.available() is False
    assert c.fetch("AAPL", "2018-01-02", "2018-01-03").status == "data_gap"


def test_polygon_flatfile_no_creds_data_gap(monkeypatch):
    monkeypatch.delenv("POLYGON_S3_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("POLYGON_S3_SECRET_ACCESS_KEY", raising=False)
    c = PolygonClient(api_key="k")
    r = c.fetch_flatfile_day("2018-01-02")
    assert r.status == "data_gap"


def test_alpha_vantage_no_mcp_data_gap():
    p = AlphaVantageMcpProvider()
    assert p.available() is False
    assert p.fetch("AAPL", "2018-01-02", "2018-01-03").status == "data_gap"


# ----------------------------------------------------------------------
# AV 注入式 mcp_call：走通 ok / rate_limited
# ----------------------------------------------------------------------
def test_alpha_vantage_injected_mcp_ok():
    csv_one = (
        "timestamp,open,high,low,close,volume\n"
        "2018-01-02 09:31:00,1,2,0.5,1.5,1000\n"
        "2018-01-15 10:00:00,2,3,1.5,2.5,2000\n"  # 区间外（end=01-10）应被剔除
    )

    def fake_call(endpoint, params):
        assert endpoint == "TIME_SERIES_INTRADAY"
        assert params["interval"] == "1min"
        assert params["adjusted"] is False
        assert params["datatype"] == "csv"
        return csv_one

    p = AlphaVantageMcpProvider(mcp_call=fake_call)
    assert p.available() is True
    r = p.fetch("AAPL", "2018-01-02", "2018-01-10")
    assert r.status == "ok"
    assert len(r.bars) == 1
    assert r.bars[0]["ts"] == "2018-01-02 09:31:00"


def test_alpha_vantage_injected_mcp_rate_limited():
    def fake_call(endpoint, params):
        return ("This is a premium endpoint. Please subscribe to a premium "
                "membership plan to access this data.")

    p = AlphaVantageMcpProvider(mcp_call=fake_call)
    assert p.fetch("AAPL", "2018-01-02", "2018-01-10").status == "rate_limited"


def test_alpha_vantage_dict_content_block():
    # MCP 内容块形式 {"content": [{"type":"text","text": csv}]}。
    csv_text = "timestamp,open,high,low,close,volume\n2018-01-02 09:31:00,1,1,1,1,1\n"

    def fake_call(endpoint, params):
        return {"content": [{"type": "text", "text": csv_text}]}

    p = AlphaVantageMcpProvider(mcp_call=fake_call)
    r = p.fetch("AAPL", "2018-01-02", "2018-01-03")
    assert r.status == "ok" and len(r.bars) == 1


def test_alpha_vantage_empty_when_no_data():
    p = AlphaVantageMcpProvider(mcp_call=lambda e, pr: None)
    assert p.fetch("AAPL", "2018-01-02", "2018-01-03").status == "empty"


# ----------------------------------------------------------------------
# 工厂
# ----------------------------------------------------------------------
def test_make_provider_dispatch():
    assert isinstance(make_provider("alpaca"), AlpacaClient)
    assert isinstance(make_provider("polygon"), PolygonClient)
    assert isinstance(make_provider("alpha_vantage"), AlphaVantageMcpProvider)
    assert isinstance(make_provider("mock"), MockProvider)
    # 别名。
    assert isinstance(make_provider("av"), AlphaVantageMcpProvider)


def test_make_provider_kwargs_passthrough():
    a = make_provider("alpaca", key_id="k", secret="s", feed="sip")
    assert a.available() and a.feed == "sip"
    m = make_provider("mock", seed=7)
    assert m.fetch("AAPL", "2018-01-02", "2018-01-03").status == "ok"


def test_make_provider_unknown_raises():
    with pytest.raises(ValueError):
        make_provider("nope")


# ----------------------------------------------------------------------
# 协议一致性：客户端满足 MinuteProvider 结构化协议
# ----------------------------------------------------------------------
def test_clients_satisfy_protocol():
    from alphaforge.providers.ingest.provider import MinuteProvider

    for prov in (AlpacaClient(), PolygonClient(), AlphaVantageMcpProvider(),
                 MockProvider()):
        assert isinstance(prov, MinuteProvider)
        assert isinstance(prov.name, str)


def test_flatfile_roundtrip_gzip():
    # 印证 fetch_flatfile_day 的 gzip 解压 + CSV 解析口径一致（不触网，自造 gz）。
    text = (
        "ticker,volume,open,close,high,low,window_start,transactions\n"
        "AAPL,1000,1,1.5,2,0.5,1514903460000000000,10\n"
    )
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
        gz.write(text.encode("utf-8"))
    decompressed = gzip.decompress(buf.getvalue()).decode("utf-8")
    bars = _parse_flatfile_csv(decompressed, extended_hours=False, symbol="AAPL")
    assert len(bars) == 1 and bars[0]["ts"] == "2018-01-02 09:31:00"
