"""统一数据源注册表与内容寻址缓存（migration.html §05，不变量 III）。

设计要点（三层不变量在数据层的实现）：

1. ``DataSource``：所有供应商（合成 / 爬虫 / MCP）的统一抽象。每个源声明 ``kind`` /
   ``capabilities`` / ``pit_level``，并实现四类读取方法。``status()`` 暴露健康与新鲜度，
   供注册表做主备回退。

2. ``DataSourceRegistry``：按能力（capability）登记多个源，每源带 ``priority``。读取某能力时
   按优先级遍历，遇到 ``status != ok`` 或数据过期（staleness 超阈）即回退到下一个源
   （主源 → 备源）。``consistency_peer`` 钩子：当同一能力存在两个源时交叉校验，差异超阈
   不覆盖主源值，而是标注 DATA_GAP 交 advisor（migration.html 不变量 III：禁止后到值静默覆盖）。

3. ``ContentAddressedCache``：内容寻址 + 版本固化的磁盘键值缓存。缓存键 = 原始响应字节哈希 +
   拉取 UTC 时刻 + 供应商 / 模型版本。``replay`` 模式强制 offline、只读已固化缓存。同一
   ``(endpoint, symbol, date)`` 出现两个不同字节哈希即判 **口径变更（caliber-change）** 事件，
   记 ``CalibreChangeEvent`` 交 advisor，绝不静默覆盖既有缓存条目。

依赖：core.utils（content_hash / write_json / read_json / get_logger）、config、stdlib、pandas。
"""

from __future__ import annotations

import abc
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd

from alphaforge.core.utils import content_hash, get_logger, read_json, write_json

log = get_logger("alphaforge.providers.registry")

# 合法能力集合（与任务规格一致）。
CAPABILITIES: frozenset[str] = frozenset(
    {"intraday", "daily", "corp_action", "universe", "news", "options", "macro"}
)

# 合法 PIT 等级（point-in-time 可回放程度）。
PIT_LEVELS: frozenset[str] = frozenset({"historical", "needs-care", "live-only"})


@dataclass
class SourceStatus:
    """数据源健康与新鲜度快照（注册表据此做主备回退）。

    Attributes:
        ok: 源是否可用（False 则注册表回退到下一优先级源）。
        last_fetch_utc: 最近一次成功拉取的 UTC 时刻（ISO 字符串），用于 staleness 判定。
        age_seconds: 数据年龄（秒）；超过 ``max_staleness_seconds`` 视为过期。
        detail: 附加诊断信息。
    """

    ok: bool = True
    last_fetch_utc: Optional[str] = None
    age_seconds: Optional[float] = None
    detail: str = ""

    def is_fresh(self, max_staleness_seconds: Optional[float]) -> bool:
        """新鲜度判定：未设阈值或年龄未知则视为新鲜。"""
        if max_staleness_seconds is None or self.age_seconds is None:
            return True
        return float(self.age_seconds) <= float(max_staleness_seconds)


class DataSource(abc.ABC):
    """统一数据源抽象（合成 / 爬虫 / MCP 共用）。

    子类必须声明三个类属性并实现读取方法。注册表只依赖此协议，不关心底层是合成还是真实供应商。

    Attributes:
        kind: 源类别标识（如 ``synthetic_us`` / ``alpha_vantage`` / ``mcp_news``）。
        capabilities: 该源提供的能力子集（CAPABILITIES 的子集）。
        pit_level: 可回放等级（historical | needs-care | live-only）。
    """

    kind: str = "abstract"
    capabilities: set[str] = set()
    pit_level: str = "needs-care"

    def status(self) -> SourceStatus:
        """默认健康（子类可覆盖以暴露真实新鲜度 / 故障）。"""
        return SourceStatus(ok=True, last_fetch_utc=None, age_seconds=None, detail="default ok")

    @abc.abstractmethod
    def read_minute(self, dates: list[str], symbols: list[str]) -> pd.DataFrame:
        """读取分钟线。返回 [trade_date, minute, symbol, open, high, low, close, volume, amount]。"""

    @abc.abstractmethod
    def read_daily(self, symbols: list[str], start: str, end: str) -> pd.DataFrame:
        """读取日线。返回 [symbol, trade_date, open, high, low, close, volume, amount]。"""

    @abc.abstractmethod
    def corp_actions(self, symbols: list[str]) -> Optional[pd.DataFrame]:
        """读取公司行动。返回 [symbol, ex_date, split_ratio, cash_div] 或 None（无事件集）。"""

    @abc.abstractmethod
    def universe_candidates(self, dates: list[str]) -> list[str]:
        """返回候选标的池（选池器据此与 ADV / 风险过滤合成最终股票池）。"""

    # --- 内容寻址辅助：子类可覆盖返回真实字节，默认用结构化摘要哈希 ---
    def raw_response_bytes(self, endpoint: str, symbol: str, date: str) -> bytes:
        """返回某 (endpoint, symbol, date) 原始响应字节（用于内容寻址哈希）。

        合成源没有网络字节，回退为确定性结构化摘要（kind + 三元组）。真实供应商应覆盖此方法
        返回原始 JSON / CSV 字节，使缓存键真正反映供应商口径。
        """
        return f"{self.kind}|{endpoint}|{symbol}|{date}".encode("utf-8")

    def version_tag(self) -> str:
        """供应商 / 模型 / 数据版本标签（写入缓存键，供应商悄改即键变化）。"""
        return f"{self.kind}:{self.pit_level}"


# ----------------------------------------------------------------------------
# 内容寻址缓存（不变量 III）
# ----------------------------------------------------------------------------


@dataclass
class CalibreChangeEvent:
    """口径变更事件：同 (endpoint, symbol, date) 出现两个不同响应哈希。

    交 advisor 审阅，标 DATA_GAP；绝不静默用后到值覆盖既有条目。
    """

    endpoint: str
    symbol: str
    date: str
    old_hash: str
    new_hash: str
    detected_utc: str

    def as_dict(self) -> dict:
        return {
            "kind": "caliber_change",
            "endpoint": self.endpoint,
            "symbol": self.symbol,
            "date": self.date,
            "old_hash": self.old_hash,
            "new_hash": self.new_hash,
            "detected_utc": self.detected_utc,
            "note": "口径变更：禁止后到值静默覆盖（migration.html 不变量 III），标 DATA_GAP 交 advisor。",
        }


class ContentAddressedCache:
    """内容寻址 + 版本固化磁盘键值缓存（migration.html 不变量 III）。

    缓存目录结构（cfg.data.cache_dir/ca_cache/ 下）::

        index.json                       # (endpoint,symbol,date) -> {content_hash, fetch_utc, version, blob}
        blobs/<content_hash>.json        # 固化的响应负载

    缓存键三元素：原始响应字节哈希 + 拉取 UTC 时刻 + 供应商 / 模型版本。
    ``replay=True`` 强制 offline、只读：未命中即报缺，不发起任何写入。
    检测到同 (endpoint,symbol,date) 两个不同哈希时，记 ``CalibreChangeEvent`` 并保留原值。
    """

    def __init__(self, cache_dir: str | Path, replay: bool = False) -> None:
        self.root = Path(cache_dir) / "ca_cache"
        self.blob_dir = self.root / "blobs"
        self.index_path = self.root / "index.json"
        self.replay = bool(replay)
        self.caliber_events: list[CalibreChangeEvent] = []
        self._index: dict[str, dict] = self._load_index()

    def _load_index(self) -> dict[str, dict]:
        if self.index_path.exists():
            try:
                return read_json(self.index_path)
            except Exception:  # pragma: no cover - 损坏索引退化为空
                log.warning("内容寻址缓存索引损坏，退化为空索引：%s", self.index_path)
        return {}

    @staticmethod
    def _key(endpoint: str, symbol: str, date: str) -> str:
        """(endpoint, symbol, date) 的稳定逻辑键。"""
        return content_hash("ca-key", endpoint, symbol, date)

    def get(self, endpoint: str, symbol: str, date: str) -> Optional[dict]:
        """读取已固化负载；未命中返回 None。"""
        meta = self._index.get(self._key(endpoint, symbol, date))
        if not meta:
            return None
        blob = self.blob_dir / f"{meta['content_hash']}.json"
        if not blob.exists():
            return None
        try:
            return read_json(blob)
        except Exception:  # pragma: no cover
            return None

    def put(self, endpoint: str, symbol: str, date: str, payload: dict,
            raw_bytes: bytes, version: str) -> dict:
        """写入负载并固化内容寻址条目。

        返回写入结果字典：``{stored, content_hash, caliber_change}``。
        - replay 模式：只读，拒绝写入（``stored=False``）。
        - 同键已有不同哈希：记口径变更事件，保留原值（``stored=False, caliber_change=True``）。
        - 同键同哈希：幂等（``stored=True``，不重复写 blob）。

        Args:
            payload: 结构化负载（实际供下游消费的内容）。
            raw_bytes: 原始响应字节（用于内容寻址哈希）。
            version: 供应商 / 模型 / 数据版本标签。
        """
        key = self._key(endpoint, symbol, date)
        chash = content_hash("ca-blob", raw_bytes.hex())
        fetch_utc = datetime.now(timezone.utc).isoformat()

        existing = self._index.get(key)
        if existing and existing.get("content_hash") != chash:
            # 同 (endpoint,symbol,date) 两个不同哈希 → 口径变更事件，禁止静默覆盖。
            ev = CalibreChangeEvent(
                endpoint=endpoint, symbol=symbol, date=date,
                old_hash=existing.get("content_hash", ""), new_hash=chash,
                detected_utc=fetch_utc,
            )
            self.caliber_events.append(ev)
            log.warning("口径变更（不变量 III）：%s/%s/%s 哈希 %s→%s，保留原值标 DATA_GAP",
                        endpoint, symbol, date, ev.old_hash[:8], chash[:8])
            return {"stored": False, "content_hash": existing.get("content_hash"),
                    "caliber_change": True}

        if self.replay:
            # replay 强制只读：不写入，命中既有同哈希条目方可消费。
            return {"stored": False, "content_hash": chash, "caliber_change": False,
                    "note": "replay offline 只读，未写入"}

        if existing and existing.get("content_hash") == chash:
            return {"stored": True, "content_hash": chash, "caliber_change": False}

        self.blob_dir.mkdir(parents=True, exist_ok=True)
        write_json(self.blob_dir / f"{chash}.json", payload)
        self._index[key] = {
            "endpoint": endpoint, "symbol": symbol, "date": date,
            "content_hash": chash, "fetch_utc": fetch_utc, "version": version,
        }
        self._flush_index()
        return {"stored": True, "content_hash": chash, "caliber_change": False}

    def _flush_index(self) -> None:
        if self.replay:
            return
        write_json(self.index_path, self._index)

    def events_as_dicts(self) -> list[dict]:
        return [e.as_dict() for e in self.caliber_events]


# ----------------------------------------------------------------------------
# 数据源注册表（主备回退 + consistency_peer）
# ----------------------------------------------------------------------------


@dataclass
class ConsistencyResult:
    """两源同能力交叉校验结果。"""

    capability: str
    primary_kind: str
    peer_kind: str
    max_rel_diff: float
    threshold: float
    consistent: bool
    note: str = ""
    n_compared: int = 0

    def as_dict(self) -> dict:
        return {
            "capability": self.capability,
            "primary": self.primary_kind,
            "peer": self.peer_kind,
            "max_rel_diff": round(float(self.max_rel_diff), 6),
            "threshold": self.threshold,
            "consistent": bool(self.consistent),
            "n_compared": self.n_compared,
            "note": self.note,
        }


@dataclass(order=True)
class _Registered:
    """注册条目（按 priority 升序排序，数值小者优先）。"""

    priority: int
    source: DataSource = field(compare=False)


class DataSourceRegistry:
    """按能力登记数据源；提供主备回退与 consistency_peer 交叉校验。

    用法::

        reg = DataSourceRegistry(cfg)
        reg.register(synthetic, priority=0)            # 主源
        reg.register(backup, priority=1)               # 备源
        src = reg.primary("intraday")                  # 取主源（健康且新鲜）
        df, used = reg.read_with_fallback("daily", lambda s: s.read_daily(...))
    """

    def __init__(self, cfg=None, max_staleness_seconds: Optional[float] = None) -> None:
        self.cfg = cfg
        self.max_staleness_seconds = max_staleness_seconds
        # capability -> 已排序注册条目列表。
        self._by_cap: dict[str, list[_Registered]] = {c: [] for c in CAPABILITIES}
        self._all: list[_Registered] = []

    def register(self, source: DataSource, priority: int = 0) -> None:
        """登记一个源。其声明的每个能力都进入对应能力桶并按 priority 重排。"""
        bad = set(source.capabilities) - CAPABILITIES
        if bad:
            raise ValueError(f"未知能力: {sorted(bad)}；合法集合 {sorted(CAPABILITIES)}")
        if source.pit_level not in PIT_LEVELS:
            raise ValueError(f"未知 pit_level: {source.pit_level}；合法 {sorted(PIT_LEVELS)}")
        entry = _Registered(priority=priority, source=source)
        self._all.append(entry)
        for cap in source.capabilities:
            self._by_cap[cap].append(entry)
            self._by_cap[cap].sort()

    def sources_for(self, capability: str) -> list[DataSource]:
        """返回某能力的所有源（按优先级升序）。"""
        return [e.source for e in self._by_cap.get(capability, [])]

    def primary(self, capability: str) -> Optional[DataSource]:
        """返回某能力的主源：首个 status.ok 且新鲜的源；都不可用则返回 None。"""
        for entry in self._by_cap.get(capability, []):
            st = entry.source.status()
            if st.ok and st.is_fresh(self.max_staleness_seconds):
                return entry.source
        return None

    def read_with_fallback(self, capability: str, reader) -> tuple[object, Optional[DataSource]]:
        """按优先级遍历该能力的源，跳过不健康 / 过期 / 抛错者，返回首个成功结果。

        Args:
            capability: 目标能力。
            reader: ``Callable[[DataSource], object]``，对选中源执行实际读取。

        Returns:
            (结果, 使用的源)；全部失败时 (None, None)。
        """
        last_err: Optional[Exception] = None
        for entry in self._by_cap.get(capability, []):
            src = entry.source
            st = src.status()
            if not st.ok:
                log.info("跳过不健康源 %s（能力 %s）：%s", src.kind, capability, st.detail)
                continue
            if not st.is_fresh(self.max_staleness_seconds):
                log.info("跳过过期源 %s（能力 %s，age=%s）", src.kind, capability, st.age_seconds)
                continue
            try:
                return reader(src), src
            except Exception as exc:  # 主源读取失败 → 回退下一个
                last_err = exc
                log.warning("源 %s 读取能力 %s 失败，回退备源：%s", src.kind, capability, exc)
                continue
        if last_err is not None:
            log.error("能力 %s 全部源回退失败，最后错误：%s", capability, last_err)
        return None, None

    def consistency_peer(
        self,
        capability: str,
        key_cols: list[str],
        value_col: str,
        reader,
        threshold: float = 0.01,
    ) -> Optional[ConsistencyResult]:
        """两源同能力交叉校验：主源 vs 次优源在 ``value_col`` 的相对差。

        差异超过 ``threshold`` 时 **不覆盖** 主源值，仅返回 ``consistent=False`` 的结果供 advisor
        标注 DATA_GAP（migration.html 不变量 III：禁止后到值静默覆盖）。

        Args:
            key_cols: 对齐键（如 [symbol, trade_date]）。
            value_col: 比较列（如 close）。
            reader: ``Callable[[DataSource], pd.DataFrame]``。
            threshold: 相对差阈值（默认 1%）。

        Returns:
            ConsistencyResult；不足两个源时返回 None。
        """
        srcs = self.sources_for(capability)
        if len(srcs) < 2:
            return None
        primary, peer = srcs[0], srcs[1]
        try:
            a = reader(primary)
            b = reader(peer)
        except Exception as exc:  # pragma: no cover - 任一源失败则跳过校验
            log.warning("consistency_peer 读取失败，跳过校验：%s", exc)
            return None
        if a is None or b is None or len(a) == 0 or len(b) == 0:
            return None

        merged = a[key_cols + [value_col]].merge(
            b[key_cols + [value_col]], on=key_cols, how="inner", suffixes=("_p", "_q")
        )
        if merged.empty:
            return ConsistencyResult(
                capability=capability, primary_kind=primary.kind, peer_kind=peer.kind,
                max_rel_diff=0.0, threshold=threshold, consistent=True, n_compared=0,
                note="两源无重叠键，未比较",
            )
        denom = merged[f"{value_col}_p"].abs().clip(lower=1e-9)
        rel = (merged[f"{value_col}_p"] - merged[f"{value_col}_q"]).abs() / denom
        max_diff = float(rel.max())
        consistent = max_diff <= threshold
        note = "一致" if consistent else (
            f"差异 {max_diff:.4f} 超阈 {threshold}：保留主源 {primary.kind} 值，标 DATA_GAP 交 advisor")
        if not consistent:
            log.warning("consistency_peer（%s）%s vs %s 差异超阈：%s", capability,
                        primary.kind, peer.kind, note)
        return ConsistencyResult(
            capability=capability, primary_kind=primary.kind, peer_kind=peer.kind,
            max_rel_diff=max_diff, threshold=threshold, consistent=consistent,
            n_compared=int(len(merged)), note=note,
        )
