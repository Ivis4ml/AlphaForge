"""Alpha Vantage MCP host 适配器（migration.html §05：AV 主力，按 PIT 类别分流）。

Alpha Vantage 是美股历史回测主力（历史深、PIT 参数友好）。本适配器：

- 编码 endpoint → data_kind → PIT 类别 → 入面板规则 → 密钥（free/paid）映射（见 :data:`AV_ENDPOINT_MAP`）。
- 经基类三道强制变换把 AV 响应映射到 alphaforge 列契约。
- 离线（``mcp_call is None``）时所有读取返回空帧 + DATA_GAP，绝不抛出。

PIT 类别（四档）：

- ``pit-safe``     历史可复现可入回测（如 LISTING_STATUS）。
- ``historical``   按日切片可入回测（如 TIME_SERIES_DAILY 未复权、TIME_SERIES_INTRADAY 历史月）。
- ``needs-care``   须 PIT 对齐 / 模型维注记（SPLITS·DIVIDENDS / NEWS_SENTIMENT / HISTORICAL_OPTIONS /
                   fundamentals / holdings / macro）。
- ``live``         仅监控 / 盘后，禁入回测（REALTIME_* / GLOBAL_QUOTE / BULK_QUOTES / MARKET_STATUS）。

密钥（migration.html §05 与 §12）：AV 免费档约 25 req/day。免费：TIME_SERIES_DAILY、SPLITS、DIVIDENDS、
LISTING_STATUS、NEWS_SENTIMENT（限速）、macro（TREASURY_YIELD/FED_FUNDS/CPI）。付费：1min full
（TIME_SERIES_INTRADAY 深历史 / 全量）、HISTORICAL_OPTIONS、REALTIME_* 期权、部分 fundamentals/holdings/quotes。
"""

from __future__ import annotations

from typing import Optional

import pandas as pd

from alphaforge.core.utils import get_logger
from alphaforge.providers.mcp_host import (
    DataGap,
    McpDataSource,
    MODEL_DIM_LOOKAHEAD_NOTE,
    _empty_daily_frame,
    _empty_minute_frame,
)

log = get_logger("alphaforge.providers.mcp_av")


# endpoint → 元信息。pit_class ∈ {pit-safe, historical, needs-care, live}。
# key ∈ {free, paid, free-rate-limited}；panel_rule 为入面板规则（人读说明）。
AV_ENDPOINT_MAP: dict[str, dict] = {
    "TIME_SERIES_INTRADAY": {
        "data_kind": "minute_spot", "pit_class": "historical", "key": "paid",
        "capability": "intraday",
        "panel_rule": "历史月（month, adjusted=false）入回测；当日 bar 剔除或入 live；1min full 需付费档。",
        "subclass": {"historical_month": "historical", "live_day": "live"},
        "model_lookahead": False,
    },
    "TIME_SERIES_DAILY": {
        "data_kind": "daily", "pit_class": "historical", "key": "free",
        "capability": "daily",
        "panel_rule": "未复权日线，入面板；close_adj 本地自算（CorporateActionModel）。",
        "model_lookahead": False,
    },
    "TIME_SERIES_DAILY_ADJUSTED": {
        "data_kind": "daily_adjusted", "pit_class": "needs-care", "key": "paid",
        "capability": "daily",
        "panel_rule": "供应商复权含隐含前视，不入面板；仅离线核对本地复权。",
        "model_lookahead": False,
    },
    "SPLITS": {
        "data_kind": "corporate_action", "pit_class": "needs-care", "key": "free",
        "capability": "corp_action",
        "panel_rule": "供本地 CorporateActionModel 生成 close_adj（事件集版本固化）；供应商可回填→口径变更事件。",
        "model_lookahead": False,
    },
    "DIVIDENDS": {
        "data_kind": "corporate_action", "pit_class": "needs-care", "key": "free",
        "capability": "corp_action",
        "panel_rule": "同 SPLITS：供本地复权自算，版本固化，禁静默重算历史 close_adj。",
        "model_lookahead": False,
    },
    "LISTING_STATUS": {
        "data_kind": "listing_status", "pit_class": "pit-safe", "key": "free",
        "capability": "universe",
        "panel_rule": "(date, active|delisted) 逐日缓存建 survivorship-free 成分史；退市日供应商可修订→版本固化。",
        "model_lookahead": False,
    },
    "NEWS_SENTIMENT": {
        "data_kind": "news_sentiment", "pit_class": "needs-care", "key": "free-rate-limited",
        "capability": "news",
        "panel_rule": "按 time_published 切片；缓存 raw + 模型版本；情绪分为模型回算值，须模型维注记。",
        "model_lookahead": True,
    },
    "HISTORICAL_OPTIONS": {
        "data_kind": "options_chain", "pit_class": "needs-care", "key": "paid",
        "capability": "options",
        "panel_rule": "固定为当日发布值；IV/希腊标“模型回算”（模型维前视），强制 PIT。",
        "model_lookahead": True,
    },
    "REALTIME_OPTIONS": {
        "data_kind": "options_live", "pit_class": "live", "key": "paid",
        "capability": "options",
        "panel_rule": "live：只进 live/ 与盘后，禁入回测（结构隔离）。",
        "model_lookahead": False,
    },
    "REALTIME_PUT_CALL_RATIO": {
        "data_kind": "options_live", "pit_class": "live", "key": "paid",
        "capability": "options",
        "panel_rule": "live：实时 PCR，禁入回测。",
        "model_lookahead": False,
    },
    "REALTIME_BULK_QUOTES": {
        "data_kind": "quotes_live", "pit_class": "live", "key": "paid",
        "capability": "intraday",
        "panel_rule": "live：严禁入回测；仅监控 / 日历校验 / freshness。",
        "model_lookahead": False,
    },
    "GLOBAL_QUOTE": {
        "data_kind": "quotes_live", "pit_class": "live", "key": "free-rate-limited",
        "capability": "intraday",
        "panel_rule": "live：当前快照，禁入回测；仅监控 / freshness。",
        "model_lookahead": False,
    },
    "MARKET_STATUS": {
        "data_kind": "quotes_live", "pit_class": "live", "key": "free",
        "capability": "intraday",
        "panel_rule": "live：市场开闭状态，仅日历校验 / 监控。",
        "model_lookahead": False,
    },
    # fundamentals（按披露日对齐，非 fiscalDateEnding）。
    "INCOME_STATEMENT": {"data_kind": "fundamentals", "pit_class": "needs-care", "key": "paid",
                         "capability": "macro", "panel_rule": "按 report date 披露日对齐（非 fiscalDateEnding）。",
                         "model_lookahead": False},
    "BALANCE_SHEET": {"data_kind": "fundamentals", "pit_class": "needs-care", "key": "paid",
                      "capability": "macro", "panel_rule": "按 report date 披露日对齐。", "model_lookahead": False},
    "CASH_FLOW": {"data_kind": "fundamentals", "pit_class": "needs-care", "key": "paid",
                  "capability": "macro", "panel_rule": "按 report date 披露日对齐。", "model_lookahead": False},
    "EARNINGS": {"data_kind": "fundamentals", "pit_class": "needs-care", "key": "free-rate-limited",
                 "capability": "macro", "panel_rule": "按 report date 披露日对齐。", "model_lookahead": False},
    # holdings（按 filing 对齐）。
    "INSIDER_TRANSACTIONS": {"data_kind": "holdings", "pit_class": "needs-care", "key": "paid",
                             "capability": "macro", "panel_rule": "Form 4 数日，按 filing date 对齐。",
                             "model_lookahead": False},
    "INSTITUTIONAL_HOLDINGS": {"data_kind": "holdings", "pit_class": "needs-care", "key": "paid",
                               "capability": "macro", "panel_rule": "13F 滞后约 45 天，按 filing date 对齐。",
                               "model_lookahead": False},
    # macro（首发 / vintage 值）。
    "TREASURY_YIELD": {"data_kind": "macro", "pit_class": "needs-care", "key": "free",
                       "capability": "macro", "panel_rule": "用 vintage / 首发值（非修订）；利率供期权折现。",
                       "model_lookahead": False},
    "FEDERAL_FUNDS_RATE": {"data_kind": "macro", "pit_class": "needs-care", "key": "free",
                           "capability": "macro", "panel_rule": "用 vintage / 首发值。", "model_lookahead": False},
    "CPI": {"data_kind": "macro", "pit_class": "needs-care", "key": "free",
            "capability": "macro", "panel_rule": "用 vintage / 首发值（非后续修订）。", "model_lookahead": False},
}


class AlphaVantageSource(McpDataSource):
    """Alpha Vantage MCP host 适配器（按 PIT 类别分流，离线降级 DATA_GAP）。

    capabilities = {intraday, daily, corp_action, universe, news}（options / macro 经映射可达，
    但首轮声明的 DataSource 能力集聚焦五项可入面板能力；options/macro 走专用读取方法并标 needs-care）。
    """

    kind: str = "alpha_vantage"
    capabilities: set[str] = {"intraday", "daily", "corp_action", "universe", "news"}
    pit_level: str = "needs-care"  # 多 endpoint 混合，整体保守取 needs-care

    # ------------------------------------------------------------------
    # endpoint 元信息查询
    # ------------------------------------------------------------------
    @staticmethod
    def endpoint_info(endpoint: str) -> Optional[dict]:
        """返回某 endpoint 的 PIT / data_kind / key 元信息；未知返回 None。"""
        return AV_ENDPOINT_MAP.get(endpoint.upper())

    @staticmethod
    def pit_class_of(endpoint: str) -> str:
        """返回某 endpoint 的 PIT 类别；未知按最保守的 ``needs-care``。"""
        info = AV_ENDPOINT_MAP.get(endpoint.upper())
        return info["pit_class"] if info else "needs-care"

    # ------------------------------------------------------------------
    # 读取方法（映射到列契约；离线 → 空帧 + DATA_GAP）
    # ------------------------------------------------------------------
    def read_minute(self, dates: list[str], symbols: list[str]) -> pd.DataFrame:
        """TIME_SERIES_INTRADAY → 分钟列契约。历史月 historical 入面板，当日 bar 走 live 隔离。"""
        frames: list[pd.DataFrame] = []
        gap = False
        for sym in symbols:
            resp = self.call("TIME_SERIES_INTRADAY",
                             {"symbol": sym, "interval": "1min", "adjusted": "false",
                              "outputsize": "full"})
            if resp is None:
                gap = True
                continue
            df = self._parse_intraday(resp, sym)
            if df is not None and not df.empty:
                if dates:
                    df = df[df["trade_date"].isin(set(dates))]
                frames.append(df)
        if not frames:
            return _empty_minute_frame()
        out = pd.concat(frames, ignore_index=True)
        # 变换②本地复权 + 变换③ live 隔离（历史月为 historical，保留）。
        out = self.mark_unadjusted(out)
        out = self.isolate_live(out, self.pit_class_of("TIME_SERIES_INTRADAY"))
        if gap:
            out.attrs["data_gap"] = True
            out.attrs["data_gap_note"] = "部分标的 TIME_SERIES_INTRADAY 离线/失败，标 DATA_GAP。"
        return out.reset_index(drop=True)

    def read_daily(self, symbols: list[str], start: str, end: str) -> pd.DataFrame:
        """TIME_SERIES_DAILY（未复权）→ 日线列契约。historical，入面板；close_adj 本地自算。"""
        frames: list[pd.DataFrame] = []
        gap = False
        for sym in symbols:
            resp = self.call("TIME_SERIES_DAILY", {"symbol": sym, "outputsize": "full"})
            if resp is None:
                gap = True
                continue
            df = self._parse_daily(resp, sym)
            if df is not None and not df.empty:
                df = df[(df["trade_date"] >= start) & (df["trade_date"] <= end)]
                frames.append(df)
        if not frames:
            return _empty_daily_frame()
        out = pd.concat(frames, ignore_index=True)
        out = self.mark_unadjusted(out)
        if gap:
            out.attrs["data_gap"] = True
            out.attrs["data_gap_note"] = "部分标的 TIME_SERIES_DAILY 离线/失败，标 DATA_GAP。"
        return out.reset_index(drop=True)

    def corp_actions(self, symbols: list[str]) -> Optional[pd.DataFrame]:
        """SPLITS + DIVIDENDS → 公司行动事件集（needs-care）。离线返回 None。"""
        rows: list[dict] = []
        any_resp = False
        for sym in symbols:
            sp = self.call("SPLITS", {"symbol": sym})
            dv = self.call("DIVIDENDS", {"symbol": sym})
            any_resp = any_resp or (sp is not None) or (dv is not None)
            for ev in self._parse_splits(sp, sym):
                rows.append(ev)
            for ev in self._parse_dividends(dv, sym):
                rows.append(ev)
        if not any_resp:
            return None  # 离线
        if not rows:
            return None
        df = pd.DataFrame(rows, columns=["symbol", "ex_date", "split_ratio", "cash_div"])
        df = df.groupby(["symbol", "ex_date"], as_index=False).agg(
            split_ratio=("split_ratio", "max"), cash_div=("cash_div", "sum"))
        df.attrs["pit_class"] = "needs-care"
        df.attrs["note"] = ("公司行动事件集供本地 CorporateActionModel 生成 close_adj，须版本固化；"
                            "供应商回填→口径变更事件，禁静默重算。")
        return df

    def universe_candidates(self, dates: list[str]) -> list[str]:
        """LISTING_STATUS（pit-safe）→ 给定日期活跃标的集合。离线返回 []。"""
        as_of = max(dates) if dates else None
        resp = self.call("LISTING_STATUS", {"date": as_of, "state": "active"} if as_of
                         else {"state": "active"})
        if resp is None:
            return []
        df = self._parse_listing(resp)
        if df is None or df.empty:
            return []
        active = df[df.get("status", "active") == "active"] if "status" in df.columns else df
        return sorted({str(s) for s in active["symbol"].tolist()})

    def read_news(self, symbols: list[str], time_from: str, time_to: str,
                  as_of: Optional[str] = None) -> pd.DataFrame:
        """NEWS_SENTIMENT（needs-care + 模型维前视）→ 新闻情绪。按 time_published 切片。离线 → 空帧+DATA_GAP。"""
        resp = self.call("NEWS_SENTIMENT",
                         {"tickers": ",".join(symbols), "time_from": time_from, "time_to": time_to})
        cols = ["symbol", "title", "available_time", "event_time", "sentiment_score", "relevance"]
        if resp is None:
            df = pd.DataFrame(columns=cols)
            df.attrs["data_gap"] = True
            df.attrs["data_gap_note"] = "NEWS_SENTIMENT 离线/无密钥，标 DATA_GAP。"
            return df
        df = self._parse_news(resp)
        if df is None or df.empty:
            df = pd.DataFrame(columns=cols)
        # 变换①：按 time_published(=available_time) 切片；模型维前视注记。
        df = self.annotate_pit(df, event_time_col="time_published",
                               available_time_col="time_published", as_of=as_of or time_to)
        df.attrs["model_lookahead"] = True
        df.attrs["model_lookahead_note"] = MODEL_DIM_LOOKAHEAD_NOTE
        return df

    # ------------------------------------------------------------------
    # 响应解析（AV JSON → 列契约）。结构防御性，缺字段即跳过，不抛出。
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_intraday(resp: dict, symbol: str) -> Optional[pd.DataFrame]:
        ts = next((v for k, v in resp.items() if isinstance(v, dict) and "Time Series" in k), None)
        if not ts:
            return None
        rows = []
        for stamp, bar in ts.items():
            try:
                dt = pd.to_datetime(stamp)
                rows.append({
                    "trade_date": dt.strftime("%Y-%m-%d"), "minute": dt.strftime("%H:%M"),
                    "symbol": symbol,
                    "open": float(bar.get("1. open", "nan")), "high": float(bar.get("2. high", "nan")),
                    "low": float(bar.get("3. low", "nan")), "close": float(bar.get("4. close", "nan")),
                    "volume": float(bar.get("5. volume", "nan")),
                })
            except (ValueError, TypeError):
                continue
        if not rows:
            return None
        df = pd.DataFrame(rows)
        df["amount"] = df["close"] * df["volume"]
        return df

    @staticmethod
    def _parse_daily(resp: dict, symbol: str) -> Optional[pd.DataFrame]:
        ts = resp.get("Time Series (Daily)") or next(
            (v for k, v in resp.items() if isinstance(v, dict) and "Time Series" in k), None)
        if not ts:
            return None
        rows = []
        for day, bar in ts.items():
            try:
                rows.append({
                    "symbol": symbol, "trade_date": str(day)[:10],
                    "open": float(bar.get("1. open", "nan")), "high": float(bar.get("2. high", "nan")),
                    "low": float(bar.get("3. low", "nan")), "close": float(bar.get("4. close", "nan")),
                    "volume": float(bar.get("5. volume", bar.get("6. volume", "nan"))),
                })
            except (ValueError, TypeError):
                continue
        if not rows:
            return None
        df = pd.DataFrame(rows)
        df["amount"] = df["close"] * df["volume"]
        return df

    @staticmethod
    def _parse_splits(resp: Optional[dict], symbol: str) -> list[dict]:
        if not resp:
            return []
        data = resp.get("data") or resp.get("splits") or []
        out = []
        for ev in data if isinstance(data, list) else []:
            try:
                out.append({"symbol": symbol, "ex_date": str(ev.get("effective_date", ev.get("ex_date", "")))[:10],
                            "split_ratio": float(ev.get("split_factor", ev.get("split_ratio", 1.0))),
                            "cash_div": 0.0})
            except (ValueError, TypeError):
                continue
        return [e for e in out if e["ex_date"]]

    @staticmethod
    def _parse_dividends(resp: Optional[dict], symbol: str) -> list[dict]:
        if not resp:
            return []
        data = resp.get("data") or resp.get("dividends") or []
        out = []
        for ev in data if isinstance(data, list) else []:
            try:
                out.append({"symbol": symbol, "ex_date": str(ev.get("ex_dividend_date", ev.get("ex_date", "")))[:10],
                            "split_ratio": 1.0, "cash_div": float(ev.get("amount", ev.get("cash_div", 0.0)))})
            except (ValueError, TypeError):
                continue
        return [e for e in out if e["ex_date"]]

    @staticmethod
    def _parse_listing(resp: dict) -> Optional[pd.DataFrame]:
        data = resp.get("data") or resp.get("listings")
        if isinstance(data, list) and data:
            return pd.DataFrame([{"symbol": str(r.get("symbol", "")), "status": str(r.get("status", "active"))}
                                 for r in data if r.get("symbol")])
        return None

    @staticmethod
    def _parse_news(resp: dict) -> Optional[pd.DataFrame]:
        feed = resp.get("feed") or resp.get("data") or []
        rows = []
        for it in feed if isinstance(feed, list) else []:
            tickers = it.get("ticker_sentiment") or []
            base_score = it.get("overall_sentiment_score")
            tp = it.get("time_published")
            if tickers:
                for ts in tickers:
                    rows.append({"symbol": ts.get("ticker", ""), "title": it.get("title", ""),
                                 "time_published": tp,
                                 "sentiment_score": _to_float(ts.get("ticker_sentiment_score", base_score)),
                                 "relevance": _to_float(ts.get("relevance_score"))})
            else:
                rows.append({"symbol": "", "title": it.get("title", ""), "time_published": tp,
                             "sentiment_score": _to_float(base_score), "relevance": None})
        return pd.DataFrame(rows) if rows else None


def _to_float(v) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except (ValueError, TypeError):
        return None
