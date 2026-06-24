"""分钟线供应商协议（``MinuteProvider``）+ 取数结果（``FetchResult``）+ 离线 ``MockProvider``。

本模块定义"取数源"的统一契约，使 ``Ingester`` 与具体供应商解耦：

- ``FetchResult``：单次 ``fetch`` 的标准返回（原始 / 未复权 bar 列表 + 状态 + 注记 + 原始哈希）。
- ``MinuteProvider``（Protocol）：所有供应商须满足的结构化协议（``name`` / ``available`` / ``fetch``）。
  客户端（Alpaca / Polygon / AV 付费档适配器）实现此协议即可被调度，无需继承基类。
- ``MockProvider``：种子化 GBM 风格的确定性 1min bar 生成器，对任意 (symbol, range) 可离线产出，
  使整条回填流水线无需网络 / 密钥即可端到端测试。

bar 字典契约（**原始 / 未复权**，与下游本地复权口径一致）::

    {
        "ts": "YYYY-MM-DD HH:MM:SS",   # 该 bar 起始时刻（交易所本地时间，分钟对齐）
        "open": float, "high": float, "low": float, "close": float,
        "volume": float,
        "vwap": float,           # 可选
        "trade_count": int,      # 可选
    }

依赖：stdlib + numpy；不触网、不读密钥（``MockProvider`` 恒可用）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date as _date, datetime, timedelta
from typing import Optional, Protocol, runtime_checkable

import numpy as np

from alphaforge.core.utils import content_hash, get_logger

log = get_logger("alphaforge.providers.ingest.provider")

# 合法 fetch 状态集合（与 ingest_log 记账一致）。
FETCH_STATUSES: frozenset[str] = frozenset(
    {"ok", "empty", "data_gap", "error", "rate_limited"}
)

# 正常交易时段（含开盘 09:30，不含收盘 16:00 那一分钟之后），共 390 个 1min bar。
# bar 以"起始时刻"标注：09:30 .. 15:59。
_RTH_START_MIN = 9 * 60 + 30   # 09:30
_RTH_END_MIN = 16 * 60         # 16:00（不含）
# 盘前 + 盘后延长时段（extended_hours=True 时附加）：04:00 .. 09:29 与 16:00 .. 19:59。
_EXT_PRE_START_MIN = 4 * 60    # 04:00
_EXT_POST_END_MIN = 20 * 60    # 20:00（不含）

# 美股节假日（与合成源同口径的常见 NYSE 全休日，2015-2030 主要日期）。
# 用于 MockProvider 跳过非交易日；真实供应商自带日历，此处仅服务离线确定性。
_HOLIDAYS: frozenset[str] = frozenset({
    # 元旦 / 马丁路德金日 / 总统日 / 耶稣受难日 / 阵亡将士日 / 六月节 / 独立日 /
    # 劳动节 / 感恩节 / 圣诞节（仅列常见固定与可推日，覆盖测试区间足矣）。
    "2015-01-01", "2015-01-19", "2015-02-16", "2015-04-03", "2015-05-25",
    "2015-07-03", "2015-09-07", "2015-11-26", "2015-12-25",
    "2016-01-01", "2016-01-18", "2016-02-15", "2016-03-25", "2016-05-30",
    "2016-07-04", "2016-09-05", "2016-11-24", "2016-12-26",
    "2017-01-02", "2017-01-16", "2017-02-20", "2017-04-14", "2017-05-29",
    "2017-07-04", "2017-09-04", "2017-11-23", "2017-12-25",
    "2018-01-01", "2018-01-15", "2018-02-19", "2018-03-30", "2018-05-28",
    "2018-07-04", "2018-09-03", "2018-11-22", "2018-12-25",
    "2019-01-01", "2019-01-21", "2019-02-18", "2019-04-19", "2019-05-27",
    "2019-07-04", "2019-09-02", "2019-11-28", "2019-12-25",
    "2020-01-01", "2020-01-20", "2020-02-17", "2020-04-10", "2020-05-25",
    "2020-07-03", "2020-09-07", "2020-11-26", "2020-12-25",
    "2021-01-01", "2021-01-18", "2021-02-15", "2021-04-02", "2021-05-31",
    "2021-07-05", "2021-09-06", "2021-11-25", "2021-12-24",
    "2022-01-17", "2022-02-21", "2022-04-15", "2022-05-30", "2022-06-20",
    "2022-07-04", "2022-09-05", "2022-11-24", "2022-12-26",
    "2023-01-02", "2023-01-16", "2023-02-20", "2023-04-07", "2023-05-29",
    "2023-06-19", "2023-07-04", "2023-09-04", "2023-11-23", "2023-12-25",
    "2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27",
    "2024-06-19", "2024-07-04", "2024-09-02", "2024-11-28", "2024-12-25",
    "2025-01-01", "2025-01-20", "2025-02-17", "2025-04-18", "2025-05-26",
    "2025-06-19", "2025-07-04", "2025-09-01", "2025-11-27", "2025-12-25",
})


@dataclass
class FetchResult:
    """单次 ``fetch`` 的标准返回。

    Attributes:
        bars: 原始 / 未复权 1min bar 字典列表（见模块 docstring 的契约）。``status != ok`` 时通常为空。
        status: 取数状态，必须取自 :data:`FETCH_STATUSES`：
            ``ok`` 成功且有数据；``empty`` 成功但区间内确无数据（如停牌 / 上市前）；
            ``data_gap`` 数据缺口（供应商缺包，绝不伪造）；``error`` 瞬时 / 永久错误；
            ``rate_limited`` 触发限速（调度器据此退避重试）。
        note: 人读注记（错误信息 / 缺口原因 / 分页统计等）。
        raw_hash: 原始响应内容寻址哈希（供口径变更检测 / 缓存键；可空）。
    """

    bars: list[dict] = field(default_factory=list)
    status: str = "ok"
    note: str = ""
    raw_hash: str = ""

    def __post_init__(self) -> None:
        if self.status not in FETCH_STATUSES:
            raise ValueError(
                f"非法 status {self.status!r}，须取自 {sorted(FETCH_STATUSES)}"
            )

    @property
    def n_bars(self) -> int:
        return len(self.bars)


@runtime_checkable
class MinuteProvider(Protocol):
    """分钟线供应商协议（结构化 Protocol，实现者无需继承）。

    客户端 agent 据此契约实现真实供应商适配器（Alpaca / Polygon / AV 付费档）。``Ingester``
    只依赖此协议，对底层是 mock 还是真实源无感知。

    Attributes:
        name: 供应商标识（写入 ``ingest_log`` 与 ``minute`` 表的 ``source`` 列），如
            ``"mock"`` / ``"alpaca"`` / ``"polygon"`` / ``"av_premium"``。
    """

    name: str

    def available(self) -> bool:
        """供应商是否就绪（密钥 / 配置齐备且可用）。False 时调度器应跳过并提示。"""
        ...

    def fetch(
        self,
        symbol: str,
        start: str,
        end: str,
        *,
        interval: str = "1min",
        extended_hours: bool = False,
    ) -> FetchResult:
        """拉取 ``[start, end]`` 闭区间（``YYYY-MM-DD``，含端点）的 bar。

        供应商内部负责分页（多数 API 单次返回有上限）；返回聚合后的 ``FetchResult``。
        ``interval`` 默认 ``"1min"``；``extended_hours`` 为真时附加盘前盘后延长时段 bar。
        实现者绝不应在缺数据时伪造，而应返回 ``empty`` / ``data_gap`` 状态。
        """
        ...


class MockProvider:
    """离线确定性分钟线供应商（种子化 GBM 风格路径）。

    对任意 ``(symbol, [start, end])`` 产出可复现的原始 1min bar，使整条回填流水线无需网络 /
    密钥即可端到端测试。同一 ``seed`` + 同一 (symbol, 日期) 始终产出逐位相同的 bar
    （路径只由 ``seed``、symbol 哈希、绝对交易日序号决定，与请求区间的切法无关），因此
    分月回填与整段回填在重叠日上结果一致。

    可注入 ``empty_symbols`` / ``gap_symbols`` 以在离线测试中模拟 ``empty`` / ``data_gap`` 分支。
    """

    name: str = "mock"

    def __init__(
        self,
        seed: int = 20260618,
        *,
        empty_symbols: Optional[set[str]] = None,
        gap_symbols: Optional[set[str]] = None,
    ) -> None:
        self.seed = int(seed)
        self.empty_symbols = {s.upper() for s in (empty_symbols or set())}
        self.gap_symbols = {s.upper() for s in (gap_symbols or set())}

    def available(self) -> bool:
        """MockProvider 恒可用（不依赖密钥 / 网络）。"""
        return True

    # ------------------------------------------------------------------
    # 协议实现
    # ------------------------------------------------------------------
    def fetch(
        self,
        symbol: str,
        start: str,
        end: str,
        *,
        interval: str = "1min",
        extended_hours: bool = False,
    ) -> FetchResult:
        sym = symbol.upper()
        if sym in self.empty_symbols:
            return FetchResult(bars=[], status="empty", note="mock: 该标的配置为无数据")
        if sym in self.gap_symbols:
            return FetchResult(bars=[], status="data_gap",
                               note="mock: 该标的配置为数据缺口")
        try:
            s = _parse_date(start)
            e = _parse_date(end)
        except ValueError as exc:
            return FetchResult(bars=[], status="error", note=f"mock: 日期解析失败 {exc}")
        if e < s:
            return FetchResult(bars=[], status="error",
                               note=f"mock: 区间逆序 start={start} > end={end}")

        days = _trading_days(s, e)
        if not days:
            return FetchResult(bars=[], status="empty",
                               note="mock: 区间内无交易日（全为周末 / 节假日）")

        minutes = _bar_minutes(extended_hours)
        bars = self._gen_bars(sym, days, minutes)
        if not bars:
            return FetchResult(bars=[], status="empty", note="mock: 无 bar 生成")
        raw_hash = content_hash("mock", self.seed, sym, start, end, interval,
                                extended_hours, len(bars))
        return FetchResult(bars=bars, status="ok",
                           note=f"mock: {len(days)} 交易日 × {len(minutes)} bar/日",
                           raw_hash=raw_hash)

    # ------------------------------------------------------------------
    # 确定性 bar 生成
    # ------------------------------------------------------------------
    def _gen_bars(self, sym: str, days: list[_date], minutes: list[int]) -> list[dict]:
        """逐交易日生成 OHLCV bar。

        每个交易日的路径由 ``(seed, symbol, 绝对日序号)`` 确定，与本次请求的区间切法无关，
        从而保证"分月回填"在重叠日上与"整段回填"逐位一致（关键的可续传 / 可复现性质）。
        """
        p0, mu, vol = _symbol_params(sym)
        n_bar = len(minutes)
        # 每 bar 时间步（年），按交易时段总分钟数折算（每年 ~252 交易日）。
        dt = 1.0 / (252.0 * max(1, n_bar))
        sigma_bar = vol * math.sqrt(dt)
        drift_bar = (mu - 0.5 * vol * vol) * dt

        bars: list[dict] = []
        for d in days:
            day_ordinal = d.toordinal()
            rng = np.random.default_rng(self._day_seed(sym, day_ordinal))
            # 当日开盘锚：纯由 (seed, symbol, 绝对日序号) 决定，与本次请求的区间切法无关，
            # 从而保证"分月回填"在重叠日上与"整段回填"逐位一致（可续传 / 可复现的关键）。
            open_anchor = self._day_open_anchor(sym, day_ordinal, p0, mu, vol)

            z = rng.standard_normal(n_bar)
            log_ret = drift_bar + sigma_bar * z
            log_price = math.log(open_anchor) + np.cumsum(log_ret)
            close = np.exp(log_price)
            open_ = np.empty(n_bar, dtype="float64")
            open_[0] = open_anchor
            open_[1:] = close[:-1]

            span = np.abs(log_ret) * close * 1.5 + close * 1e-4
            extra = np.abs(rng.standard_normal(n_bar)) * span * 0.5
            hi_base = np.maximum(open_, close)
            lo_base = np.minimum(open_, close)
            high = np.maximum(hi_base + extra, hi_base)
            low = np.minimum(np.maximum(lo_base - extra, close * 0.01), lo_base)

            # 日内 U 型成交量。
            x = np.linspace(0.0, 1.0, n_bar) if n_bar > 1 else np.array([0.5])
            u_shape = 0.6 + 1.8 * (np.power(x - 0.5, 2) * 4.0)
            u_shape = u_shape / u_shape.mean()
            scale = max(1.0, 5.0e9 / p0)
            base_vol = scale * (0.7 + 0.6 * rng.random(n_bar))
            volume = np.maximum(np.round(base_vol * u_shape), 1.0)

            # VWAP（典型价加权近似）与 trade_count（与量同量级的确定性派生）。
            typical = (high + low + close) / 3.0
            day_str = d.isoformat()
            for i, m in enumerate(minutes):
                hh, mm = divmod(m, 60)
                bars.append({
                    "ts": f"{day_str} {hh:02d}:{mm:02d}:00",
                    "open": round(float(open_[i]), 4),
                    "high": round(float(high[i]), 4),
                    "low": round(float(low[i]), 4),
                    "close": round(float(close[i]), 4),
                    "volume": float(volume[i]),
                    "vwap": round(float(typical[i]), 4),
                    "trade_count": int(max(1, volume[i] // 100)),
                })
            prev_close = float(close[-1])
        return bars

    def _day_seed(self, sym: str, day_ordinal: int) -> int:
        """每 (symbol, 交易日) 确定性子种子。"""
        h = 0
        for ch in sym:
            h = (h * 131 + ord(ch)) & 0xFFFFFFFF
        return (self.seed * 1000003 + h * 2654435761 + day_ordinal * 40503) & 0x7FFFFFFF

    def _day_open_anchor(self, sym: str, day_ordinal: int, p0: float, mu: float,
                         vol: float) -> float:
        """当日开盘锚价：仅由 (seed, symbol, 绝对日序号) 决定的确定性慢漂移。

        以 ``p0`` 起步，叠加按日序号偏移的低频正弦漂移与一个由日序号哈希派生的小幅高斯，
        使相邻交易日之间存在连续的"隔夜"价位变化，但任一日的锚价不依赖请求区间内其他日的状态
        （即与切片方式无关）。年化漂移 ``mu`` 折算为每日漂移叠加。
        """
        # 用独立子种子产出该日锚价扰动（与 bar 内 rng 解耦，避免影响日内路径）。
        anchor_rng = np.random.default_rng((self._day_seed(sym, day_ordinal) ^ 0x5BD1E995)
                                           & 0x7FFFFFFF)
        # 以日序号为相位的低频确定性漂移（覆盖多年的缓慢趋势）。
        phase = (day_ordinal % 504) / 504.0  # ~两年周期
        trend = math.sin(2.0 * math.pi * phase) * vol * 0.8
        daily_drift = (mu / 252.0) * (day_ordinal % 252)
        noise = anchor_rng.standard_normal() * vol * 0.05
        log_anchor = math.log(p0) + trend + daily_drift + noise
        return float(math.exp(log_anchor))


# ----------------------------------------------------------------------
# 模块级辅助（纯函数，确定性）
# ----------------------------------------------------------------------
def _parse_date(s: str) -> _date:
    return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()


def _trading_days(start: _date, end: _date) -> list[_date]:
    """[start, end] 闭区间内的交易日 = 工作日 − 节假日。"""
    out: list[_date] = []
    cur = start
    one = timedelta(days=1)
    while cur <= end:
        if cur.weekday() < 5 and cur.isoformat() not in _HOLIDAYS:
            out.append(cur)
        cur += one
    return out


def _bar_minutes(extended_hours: bool) -> list[int]:
    """返回一交易日的 bar 起始分钟（自午夜起的分钟数）列表。

    常规时段 09:30..15:59（390 bar）；extended_hours 时附加 04:00..09:29 与 16:00..19:59。
    """
    if extended_hours:
        rng = list(range(_EXT_PRE_START_MIN, _EXT_POST_END_MIN))
    else:
        rng = list(range(_RTH_START_MIN, _RTH_END_MIN))
    return rng


def _symbol_params(sym: str) -> tuple[float, float, float]:
    """由 symbol 哈希确定性派生 (起始价, 年化漂移, 年化波动率)，覆盖任意 ticker。"""
    h = 0
    for ch in sym:
        h = (h * 131 + ord(ch)) & 0xFFFFFFFF
    p0 = 20.0 + (h % 50000) / 100.0          # 20 .. ~520
    mu = -0.05 + ((h >> 7) % 40) / 100.0     # -0.05 .. 0.35
    vol = 0.15 + ((h >> 13) % 50) / 100.0    # 0.15 .. 0.65
    return p0, mu, vol
