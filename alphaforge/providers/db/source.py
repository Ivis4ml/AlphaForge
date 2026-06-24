"""``DbMinuteSource``：把 ``MinuteDB`` 包装为统一 ``DataSource`` 协议，喂给 ``build_panel``。

存储与供应商无关：无论分钟数据来自 Alpaca / Polygon / Alpha Vantage / mock，写入同一
``MinuteDB`` 后均经本源以一致口径读出。``build_panel`` 只依赖 ``DataSource`` 协议，因此可在
合成源与 DB 源之间无缝切换。

签名适配（DataSource ABC vs MinuteDB）：
- ABC ``read_minute(dates, symbols)`` → 由 dates 求 [min, max] 区间委托 ``db.read_minute``，
  并补出 ``amount``（vwap×volume，缺 vwap 时退化为 close×volume），再按 dates 过滤。
- ABC ``read_daily(symbols, start, end)`` → 直接委托 ``db.read_daily``，补 ``amount``。
- ``corp_actions`` / ``universe_candidates`` 委托 DB 对应方法。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import pandas as pd

from alphaforge.core.utils import get_logger
from alphaforge.providers.db.minute_db import MinuteDB
from alphaforge.providers.registry import DataSource, SourceStatus

log = get_logger("alphaforge.providers.db.source")


class DbMinuteSource(DataSource):
    """基于 ``MinuteDB`` 的历史数据源（DataSource 实现）。

    Attributes:
        kind: ``db_minute``。
        capabilities: {intraday, daily, corp_action, universe}。
        pit_level: ``historical``（库内为已固化历史数据，完全可回放）。
    """

    kind: str = "db_minute"
    capabilities: set[str] = {"intraday", "daily", "corp_action", "universe"}
    pit_level: str = "historical"

    def __init__(self, db: MinuteDB, rth_only: bool = True) -> None:
        """包装一个 ``MinuteDB``。

        Args:
            db: 已初始化的时序库。
            rth_only: 读分钟时是否仅取常规交易时段（默认 True）。
        """
        self.db = db
        self.rth_only = bool(rth_only)
        self._created_utc = datetime.now(timezone.utc).isoformat()

    # ------------------------------------------------------------------
    # 健康 / 版本
    # ------------------------------------------------------------------
    def status(self) -> SourceStatus:
        return SourceStatus(
            ok=True, last_fetch_utc=self._created_utc, age_seconds=0.0,
            detail=f"db_minute store at {self.db.root}",
        )

    def version_tag(self) -> str:
        return f"{self.kind}:{self.pit_level}"

    # ------------------------------------------------------------------
    # 交易日（由库内数据派生，供 build_panel 枚举可用日）
    # ------------------------------------------------------------------
    def trading_days(self, start: str, end: str) -> list[str]:
        """区间内库中实际有分钟数据的交易日（委托 ``MinuteDB.trading_days``）。"""
        return self.db.trading_days(start, end)

    # ------------------------------------------------------------------
    # DataSource 读取接口
    # ------------------------------------------------------------------
    def read_minute(self, dates: list[str], symbols: list[str]) -> pd.DataFrame:
        """读取分钟线，返回 [trade_date, minute, symbol, open, high, low, close, volume, amount]。

        ``dates`` 为目标交易日列表（'YYYY-MM-DD'）；以其 [min, max] 求区间一次性读库，再按
        ``dates`` 精确过滤。``amount`` 由 vwap×volume 推导（缺 vwap 时 close×volume）。
        """
        out_cols = ["trade_date", "minute", "symbol", "open", "high",
                    "low", "close", "volume", "amount"]
        if not dates or not symbols:
            return pd.DataFrame(columns=out_cols)
        ds = sorted(str(d)[:10] for d in dates)
        start, end = ds[0], ds[-1]
        df = self.db.read_minute(symbols, start, end, rth_only=self.rth_only)
        if df.empty:
            return pd.DataFrame(columns=out_cols)
        df = df[df["trade_date"].isin(set(ds))].copy()
        if df.empty:
            return pd.DataFrame(columns=out_cols)
        df = self._with_amount(df)
        return df[out_cols].sort_values(["symbol", "trade_date", "minute"]).reset_index(drop=True)

    def read_daily(self, symbols: list[str], start: str, end: str) -> pd.DataFrame:
        """读取日线，返回 [symbol, trade_date, open, high, low, close, volume, amount]。"""
        out_cols = ["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount"]
        if not symbols:
            return pd.DataFrame(columns=out_cols)
        df = self.db.read_daily(symbols, start, end)
        if df.empty:
            return pd.DataFrame(columns=out_cols)
        df = self._with_amount(df)
        return df[out_cols].sort_values(["symbol", "trade_date"]).reset_index(drop=True)

    def corp_actions(self, symbols: list[str]) -> Optional[pd.DataFrame]:
        """读取公司行动，返回 [symbol, ex_date, split_ratio, cash_div] 或 None。"""
        return self.db.read_corp_actions(symbols)

    def universe_candidates(self, dates: list[str]) -> list[str]:
        """候选标的池：在给定交易日区间内库中有分钟数据的标的，排序去重。"""
        if not dates:
            return self.db.symbols()
        ds = sorted(str(d)[:10] for d in dates)
        start, end = ds[0], ds[-1]
        all_syms = self.db.symbols()
        if not all_syms:
            return []
        present = self.db.read_minute(all_syms, start, end, rth_only=self.rth_only)
        if present.empty:
            return []
        present = present[present["trade_date"].isin(set(ds))]
        return sorted(present["symbol"].unique().tolist())

    # ------------------------------------------------------------------
    # 元数据：从 listing 表派生 exchange / name（供 build_panel 填充）
    # ------------------------------------------------------------------
    def symbol_meta(self) -> pd.DataFrame:
        """标的静态属性（symbol / exchange / name），取自 listing 表；空表返回空 DataFrame。"""
        listing = self.db.read_listing()
        if listing.empty:
            return pd.DataFrame(columns=["symbol", "exchange", "name"])
        return listing[["symbol", "exchange", "name"]].copy()

    # ------------------------------------------------------------------
    # 辅助
    # ------------------------------------------------------------------
    @staticmethod
    def _with_amount(df: pd.DataFrame) -> pd.DataFrame:
        """补出 ``amount``：优先 vwap×volume，缺 vwap 时 close×volume。"""
        out = df.copy()
        vol = pd.to_numeric(out["volume"], errors="coerce").astype("float64")
        if "vwap" in out.columns:
            vwap = pd.to_numeric(out["vwap"], errors="coerce")
            price = vwap.where(vwap.notna(), pd.to_numeric(out["close"], errors="coerce"))
        else:
            price = pd.to_numeric(out["close"], errors="coerce")
        out["amount"] = (price.astype("float64") * vol).astype("float64")
        return out
