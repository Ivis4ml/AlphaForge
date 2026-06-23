"""MCP host 数据源基类（migration.html §05：作为 host 的三道强制变换）。

平台作为 MCP **host** 消费外部 server（Alpha Vantage / Wolfram）。任何 MCP 数据进入研究面板前，
必经三道强制变换（本基类以可文档化方法实现，子类按 endpoint 复用）：

1. **PIT 时间戳标注与切片**（:meth:`annotate_pit`）。每条记录附 ``event_time``（事件发生）与
   ``available_time``（信息可得 / 披露时刻），入面板按 ``available_time <= as_of`` 过滤。
   口径：财务按 report date（非 fiscalDateEnding）、13F 按 filing date（约滞后 45 天）、
   Form 4 按 filing date、宏观按 vintage / 首发值（非后续修订）、新闻按 time_published。

2. **复权口径本地化**（:meth:`mark_unadjusted`）。研究面板只取未复权价（``adjusted=false``），
   ``close_adj`` 由本地 CorporateActionModel 用 PIT 的 SPLITS / DIVIDENDS 自算；供应商 ``_ADJUSTED``
   含隐含前视（按当前已知 split/div 回算），仅作离线核对。本变换在帧上标注 ``adjusted=False`` 与
   本地复权说明，并拒绝把供应商 adjusted 列当作面板值。

3. **live-only 结构隔离**（:meth:`isolate_live`）。实时报价 / 实时期权链 / 实时 PCR 标
   ``pit_class=live``，写入 ``runs/<id>/live/``，replay 不可重算，schema 校验拒绝其进回测面板。
   本变换标注 ``pit_class`` 并把 ``pit_class=live`` 的行从面板帧中剔除（仅 live 通道可见）。

依赖注入：构造时传入 ``mcp_call: Callable[[str, dict], dict] | None``。内核 MCP host 在运行时提供它；
``mcp_call is None``（离线 / 无密钥）时，读取方法返回空帧 + DATA_GAP 标记，绝不抛出。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Optional

import pandas as pd

from alphaforge.core.utils import get_logger
from alphaforge.providers.registry import DataSource, SourceStatus

log = get_logger("alphaforge.providers.mcp_host")

# 模型维前视注记（NEWS_SENTIMENT 情绪分 / HISTORICAL_OPTIONS 的 IV·希腊等）。
MODEL_DIM_LOOKAHEAD_NOTE = (
    "非该历史时点真实可得值，系供应商当前模型对历史的回算值；时间维 PIT 不挡模型维前视。"
    "依赖此字段的因子须在 dossier 显式标注，并经内容寻址缓存固化模型版本。"
)

# 本地复权说明（供应商 adjusted 含隐含前视，仅离线核对）。
LOCAL_READJUST_NOTE = (
    "研究面板取未复权价（adjusted=false）；close_adj 由本地 CorporateActionModel 用 PIT 的 "
    "SPLITS/DIVIDENDS 累乘自算。供应商 _ADJUSTED 列含隐含前视（按当前已知 split/div 回算），仅作离线核对。"
)

MCP_OFFLINE_NOTE = "MCP host 离线（mcp_call=None / 无密钥）：返回空帧并标 DATA_GAP，不发起网络调用。"


def _empty_minute_frame() -> pd.DataFrame:
    df = pd.DataFrame(columns=["trade_date", "minute", "symbol", "open", "high",
                               "low", "close", "volume", "amount"])
    return _annotate_gap(df)


def _empty_daily_frame() -> pd.DataFrame:
    df = pd.DataFrame(columns=["symbol", "trade_date", "open", "high", "low",
                               "close", "volume", "amount"])
    return _annotate_gap(df)


def _annotate_gap(df: pd.DataFrame, note: str = MCP_OFFLINE_NOTE) -> pd.DataFrame:
    """在帧 ``attrs`` 上打 DATA_GAP 标记（不改变列结构，供下游识别离线 / 缺口）。"""
    df.attrs["data_gap"] = True
    df.attrs["data_gap_note"] = note
    return df


class DataGap(dict):
    """轻量 DATA_GAP 标记对象（可作 dict 消费，也便于直接 return）。"""

    def __init__(self, endpoint: str = "", note: str = MCP_OFFLINE_NOTE, **extra: Any) -> None:
        super().__init__(status="DATA_GAP", endpoint=endpoint, note=note, **extra)


class McpDataSource(DataSource):
    """MCP host 数据源基类：注入 ``mcp_call`` + 三道强制变换 + 离线降级。

    子类（如 :class:`~alphaforge.providers.mcp_av.AlphaVantageSource`）声明 endpoint→PIT 映射并把
    供应商响应映射到 alphaforge 列契约。本基类提供：

    - ``call(endpoint, params)``：经注入的 ``mcp_call`` 发起调用；离线返回 None 并记 DATA_GAP。
    - 三道强制变换：``annotate_pit`` / ``mark_unadjusted`` / ``isolate_live``。
    - 默认的 DataSource 抽象方法离线实现（空帧 + DATA_GAP），子类可覆盖填真实映射。

    Args:
        mcp_call: ``Callable[[str, dict], dict] | None``。``(endpoint, params) -> 响应 dict``。
            None 表示离线 / 无密钥，所有读取降级为 DATA_GAP。
    """

    kind: str = "mcp_abstract"
    capabilities: set[str] = set()
    pit_level: str = "needs-care"

    def __init__(self, mcp_call: Optional[Callable[[str, dict], dict]] = None) -> None:
        self.mcp_call = mcp_call
        self._created_utc = datetime.now(timezone.utc).isoformat()
        self.last_gap: Optional[dict] = None

    # ------------------------------------------------------------------
    # 健康
    # ------------------------------------------------------------------
    def online(self) -> bool:
        """是否有可用的 MCP 调用通道（注入了 mcp_call）。"""
        return self.mcp_call is not None

    def status(self) -> SourceStatus:
        if not self.online():
            return SourceStatus(ok=False, last_fetch_utc=None, age_seconds=None,
                                detail="MCP 离线（无 mcp_call），读取降级为 DATA_GAP")
        return SourceStatus(ok=True, last_fetch_utc=self._created_utc, age_seconds=0.0,
                            detail=f"MCP host {self.kind}")

    # ------------------------------------------------------------------
    # MCP 调用（离线安全）
    # ------------------------------------------------------------------
    def call(self, endpoint: str, params: dict) -> Optional[dict]:
        """经注入的 ``mcp_call`` 发起 MCP 调用；离线 / 调用失败返回 None 并记 DATA_GAP。绝不抛出。"""
        if self.mcp_call is None:
            self.last_gap = DataGap(endpoint, MCP_OFFLINE_NOTE)
            return None
        try:
            resp = self.mcp_call(endpoint, dict(params))
            if not isinstance(resp, dict):
                self.last_gap = DataGap(endpoint, f"MCP {endpoint} 返回非 dict，标 DATA_GAP")
                return None
            return resp
        except Exception as exc:  # noqa: BLE001 调用失败降级，不打断主流程
            log.warning("MCP 调用失败 %s：%s（标 DATA_GAP）", endpoint, exc)
            self.last_gap = DataGap(endpoint, f"MCP {endpoint} 调用失败：{exc}")
            return None

    # ==================================================================
    # 三道强制变换（migration.html §05）
    # ==================================================================
    def annotate_pit(
        self,
        df: pd.DataFrame,
        event_time_col: Optional[str] = None,
        available_time_col: Optional[str] = None,
        as_of: Optional[str] = None,
    ) -> pd.DataFrame:
        """变换①：PIT 时间戳标注与切片。

        确保帧含 ``event_time`` / ``available_time`` 两列（缺失则从指定源列派生，再缺则置 NaT 并标
        DATA_GAP）。若给定 ``as_of``，按 ``available_time <= as_of`` 过滤（信息可得性约束）。

        Args:
            df: 输入帧（已映射到列契约）。
            event_time_col: 充当 event_time 的源列名（如 'time' / 'fiscalDateEnding'）。
            available_time_col: 充当 available_time 的源列名（如 'time_published' / 'report_date'
                / 'filing_date' / 'vintage'）。
            as_of: 切片时点（ISO 字符串）；None 则不切片仅标注。

        Returns:
            标注（并按需切片）后的帧；空帧亦带 event_time / available_time 列。
        """
        out = df.copy()
        if "event_time" not in out.columns:
            out["event_time"] = (pd.to_datetime(out[event_time_col], errors="coerce")
                                 if event_time_col and event_time_col in out.columns else pd.NaT)
        if "available_time" not in out.columns:
            if available_time_col and available_time_col in out.columns:
                out["available_time"] = pd.to_datetime(out[available_time_col], errors="coerce")
            else:
                # 缺披露时刻：退化为 event_time，并标 DATA_GAP（PIT 不可靠）。
                out["available_time"] = out["event_time"]
                if len(out):
                    out.attrs["data_gap"] = True
                    out.attrs["data_gap_note"] = (
                        "缺 available_time（披露/可得时刻），退化为 event_time，PIT 切片可靠性降级，标 DATA_GAP。")
        if as_of is not None and len(out):
            cutoff = pd.to_datetime(as_of, errors="coerce")
            if pd.notna(cutoff):
                avail = pd.to_datetime(out["available_time"], errors="coerce")
                # available_time 未知者保守剔除（不可证明在 as_of 前可得）。
                out = out[avail.notna() & (avail <= cutoff)].reset_index(drop=True)
        out.attrs["pit_annotated"] = True
        return out

    def mark_unadjusted(self, df: pd.DataFrame) -> pd.DataFrame:
        """变换②：复权口径本地化标注。

        在帧上标注 ``adjusted=False`` 与本地复权说明；丢弃供应商 adjusted 价列（``*_adjusted`` /
        ``adjusted_close``），避免其隐含前视污染面板。``close_adj`` 留给本地 CorporateActionModel 计算。
        """
        out = df.copy()
        drop = [c for c in out.columns
                if c.endswith("_adjusted") or c in {"adjusted_close", "adj_close", "5. adjusted close"}]
        if drop:
            out = out.drop(columns=drop)
            log.info("剔除供应商 adjusted 列（隐含前视，仅离线核对）：%s", drop)
        out.attrs["adjusted"] = False
        out.attrs["readjust_note"] = LOCAL_READJUST_NOTE
        return out

    def isolate_live(self, df: pd.DataFrame, pit_class: str) -> pd.DataFrame:
        """变换③：live-only 结构隔离。

        在帧上标注 ``pit_class``。当 ``pit_class == 'live'`` 时，返回**空面板帧**（live 行不进回测面板，
        仅写 live 通道），并在 ``attrs`` 标注隔离原因；非 live 帧原样标注返回。

        Args:
            df: 输入帧。
            pit_class: 该 endpoint 的 PIT 类别（pit-safe | historical | needs-care | live）。
        """
        out = df.copy()
        out.attrs["pit_class"] = pit_class
        if pit_class == "live":
            isolated = out.iloc[0:0].copy()  # 空帧，保留列结构
            isolated.attrs["pit_class"] = "live"
            isolated.attrs["live_isolated"] = True
            isolated.attrs["data_gap"] = True
            isolated.attrs["data_gap_note"] = (
                "pit_class=live 结构隔离：实时数据写 runs/<id>/live/，replay 不可重算，"
                "schema 校验拒绝其进回测面板（migration.html §05 变换③）。")
            log.info("live-only 结构隔离：剔除 %d 行 live 数据，不进回测面板", len(out))
            return isolated
        return out

    # ==================================================================
    # DataSource 抽象方法默认实现（离线 → 空帧 + DATA_GAP）。子类按 endpoint 覆盖。
    # ==================================================================
    def read_minute(self, dates: list[str], symbols: list[str]) -> pd.DataFrame:
        return _empty_minute_frame()

    def read_daily(self, symbols: list[str], start: str, end: str) -> pd.DataFrame:
        return _empty_daily_frame()

    def corp_actions(self, symbols: list[str]) -> Optional[pd.DataFrame]:
        return None

    def universe_candidates(self, dates: list[str]) -> list[str]:
        return []
