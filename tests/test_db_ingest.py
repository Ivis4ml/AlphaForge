"""真实数据 DB + 采集框架集成测试：mock provider → MinuteDB → build_panel 自动读 DB。

验证全链路与供应商无关：采集落库、断点续传幂等、build_panel 在 DB 有数据时优先读 DB。
"""

import os
import tempfile

import pandas as pd

from alphaforge.providers.db.minute_db import MinuteDB
from alphaforge.providers.db.source import DbMinuteSource
from alphaforge.providers.ingest.clients import make_provider
from alphaforge.providers.ingest.ingester import Ingester, months
from alphaforge.providers.ingest.universe import INDEX_ETFS, load_universe


def test_months_helper():
    assert months("2018-01", "2018-03") == ["2018-01", "2018-02", "2018-03"]


def test_universe_major_has_etfs():
    u = load_universe("major")
    assert "SPY" in u and "QQQ" in u
    assert len(u) > 50
    assert "SPY" in INDEX_ETFS


def test_mock_provider_deterministic():
    mp = make_provider("mock", seed=1)
    a = mp.fetch("AAPL", "2018-01-02", "2018-01-05")
    b = mp.fetch("AAPL", "2018-01-02", "2018-01-05")
    assert a.status == "ok" and a.bars
    assert [x["ts"] for x in a.bars] == [x["ts"] for x in b.bars]  # 确定性
    bar = a.bars[0]
    assert {"ts", "open", "high", "low", "close", "volume"} <= set(bar)


def test_ingest_to_db_and_resume():
    d = tempfile.mkdtemp()
    db = MinuteDB(os.path.join(d, "db"))
    ing = Ingester(db, make_provider("mock", seed=1))
    s1 = ing.backfill(["AAPL", "MSFT"], "2018-01", "2018-02", ingested_utc="2026-01-01T00:00:00")
    assert s1["ok"] == 4 and s1["n_bars"] > 0
    n1 = db.stats()["n_bars"]
    # 续跑：全部已完成 → 0 新增，bar 数不变（幂等）
    s2 = ing.backfill(["AAPL", "MSFT"], "2018-01", "2018-02", ingested_utc="2026-01-01T00:00:00")
    assert s2["ok"] == 0
    assert db.stats()["n_bars"] == n1


def test_build_panel_reads_db(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("ALPHAFORGE_HOME", d)
    # 重载 config 使 DATA_HOME 指向临时目录
    import importlib

    import alphaforge.config as C
    importlib.reload(C)
    cfg = C.load_config()
    db = MinuteDB(cfg.data.db_dir)
    ing = Ingester(db, make_provider("mock", seed=2))
    ing.backfill(["AAPL", "MSFT", "NVDA", "SPY"], "2018-01", "2018-02", ingested_utc="2026-01-01T00:00:00")

    from alphaforge.providers.data.panel import build_panel
    from alphaforge.core.schema import has_contract
    panel, meta = build_panel(cfg, "2018-01-03", "2018-02-26", use_cache=False)
    assert len(panel) > 0
    assert has_contract(panel) == []          # 满足稳定列契约
    assert set(panel["symbol"].unique()) <= {"AAPL", "MSFT", "NVDA", "SPY"}
    importlib.reload(C)  # 复原


def test_db_source_protocol():
    d = tempfile.mkdtemp()
    db = MinuteDB(os.path.join(d, "db"))
    df = pd.DataFrame([
        {"symbol": "AAPL", "ts": f"2018-01-02 {h:02d}:{m:02d}:00", "open": 100.0, "high": 100.1,
         "low": 99.9, "close": 100.05, "volume": 1000}
        for h in range(10, 12) for m in range(0, 60)
    ])
    db.write_minute(df, source="mock", ingested_utc="2026-01-01T00:00:00")
    src = DbMinuteSource(db)
    assert src.kind == "db_minute"
    assert "intraday" in src.capabilities
