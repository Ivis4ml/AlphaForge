"""新闻数据源：Reuters / Bloomberg / WSJ 抽象 + 确定性合成实现 + PIT 归一。

本模块为美股舆情子系统提供新闻条目（``NewsItem``）与数据源协议（``NewsSource``）。
本机无实时新闻接口，因此三家来源均以「确定性合成生成器」实现：给定种子，每个 ticker 的
标题语气与该标的的收益区间（return regime）正相关，使下游情绪因子带有可学习的信号；
三家来源各有不同的报道风格与发文量。``MultiSourceNews`` 聚合多源、按 (ticker, time, title)
去重，并归一为 PIT 视图。

模型维前视警示（migration.html §05 模型维前视）：
    供应商情绪分 / NEWS_SENTIMENT 是「供应商当前模型对历史的回算值」，并非该历史时点
    真实可得。因此每条 ``NewsItem`` 同时携带 ``time_published`` 与 ``available_time``；下游
    情绪因子按 ``available_time <= as_of`` 对齐。各来源标 ``pit_level = "needs-care"``。

铁律：本模块只依赖 ``alphaforge.core`` / ``alphaforge.config`` + stdlib + numpy；不依赖
``alphaforge.kernel`` / ``alphaforge.apps`` / ``alphaforge.market``。
"""

from __future__ import annotations

import datetime as dt
import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import numpy as np

from alphaforge.core.utils import content_hash, get_logger

log = get_logger("alphaforge.providers.sentiment.news")

# 三家来源标识（与 cfg.sentiment.sources 一致）。
VALID_SOURCES: tuple[str, ...] = ("reuters", "bloomberg", "wsj")

# 每家来源在 PIT 维度的可信级别。"needs-care" 表示存在模型维前视，需谨慎对齐。
PIT_LEVEL: str = "needs-care"


@dataclass
class NewsItem:
    """单条新闻条目（PIT 双时戳）。

    属性：
        source:         来源，取值 'reuters' | 'bloomberg' | 'wsj'。
        ticker:         标的（美股 ticker，已大写）。
        time_published: 新闻名义发布时间（ISO 8601 字符串）。
        available_time: 该条目在流水线中真实可得的时间（ISO 8601）；情绪因子按它对齐 PIT。
        title:          标题。
        body:           正文。
        url:            链接（合成项为确定性占位 URL）。
        raw_sentiment:  供应商模型回算的原始情绪分（[-1,1] 或 None）；模型维前视，慎用。
    """

    source: str
    ticker: str
    time_published: str
    available_time: str
    title: str
    body: str
    url: str
    raw_sentiment: float | None = None

    def __post_init__(self) -> None:
        if self.source not in VALID_SOURCES:
            raise ValueError(f"未知新闻来源: {self.source!r}，应为 {VALID_SOURCES}")
        self.ticker = str(self.ticker).strip().upper()

    @property
    def pit_level(self) -> str:
        """PIT 可信级别。合成与真实供应商均含模型维前视，统一标 needs-care。"""
        return PIT_LEVEL

    @property
    def dedup_key(self) -> tuple[str, str, str]:
        """去重键：(ticker, 名义发布时间, 标题)。跨来源同事件归并到一条。"""
        return (self.ticker, self.time_published, self.title.strip().lower())

    def trade_date(self) -> str:
        """名义发布日（YYYY-MM-DD），用于按交易日聚合。"""
        return self.time_published[:10]

    def available_date(self) -> str:
        """真实可得日（YYYY-MM-DD），PIT 对齐用。"""
        return self.available_time[:10]

    def as_dict(self) -> dict:
        return {
            "source": self.source,
            "ticker": self.ticker,
            "time_published": self.time_published,
            "available_time": self.available_time,
            "title": self.title,
            "body": self.body,
            "url": self.url,
            "raw_sentiment": self.raw_sentiment,
            "pit_level": self.pit_level,
        }


class NewsSource(ABC):
    """新闻数据源协议。

    子类实现 ``fetch``，返回区间 [start, end] 内、覆盖给定 tickers 的 ``NewsItem`` 列表。
    每个来源声明 ``name`` / ``style`` / ``base_volume``（日均发文量基线）与 ``lookahead_note``
    （模型维前视警示），供聚合层与 digest 透传。
    """

    name: str = "abstract"
    style: str = ""
    base_volume: float = 1.0
    pit_level: str = PIT_LEVEL
    lookahead_note: str = (
        "模型回算值，非该历史时点真实可得：供应商情绪分由当前模型对历史回算，"
        "存在模型维前视；available_time 为流水线可得时刻，对齐须以其为准。"
    )

    @abstractmethod
    def fetch(self, tickers: list[str], start: str, end: str) -> list[NewsItem]:
        """抓取 [start, end]（含端点，YYYY-MM-DD）内覆盖 tickers 的新闻条目。"""
        raise NotImplementedError


def _daterange(start: str, end: str) -> list[str]:
    """生成 [start, end] 内的逐日字符串（YYYY-MM-DD，含端点）。"""
    d0 = dt.date.fromisoformat(start)
    d1 = dt.date.fromisoformat(end)
    if d1 < d0:
        return []
    return [(d0 + dt.timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]


def _stable_seed(*parts: object) -> int:
    """由任意部件派生稳定的 32 位整数种子（跨进程可复现）。"""
    h = hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return int(h[:8], 16)


def _regime_score(ticker: str, day: str) -> float:
    """合成「收益区间」分 ∈ [-1,1]：决定该 ticker 当日新闻语气的先验。

    用 (ticker, 周序) 派生一个缓变的区间分，使同一周内语气连续、ticker 间各异，
    从而让下游情绪因子相对收益区间带有可学习信号。纯确定性，不依赖任何外部行情。
    """
    iso = dt.date.fromisoformat(day).isocalendar()
    week_key = f"{iso.year}-W{iso.week:02d}"
    rng = np.random.default_rng(_stable_seed("regime", ticker, week_key))
    # 周区间均值（缓变）+ 日度小扰动（快变），squash 到 [-1,1]。
    week_mean = float(rng.normal(0.0, 0.6))
    day_rng = np.random.default_rng(_stable_seed("regime-day", ticker, day))
    daily = float(day_rng.normal(week_mean, 0.3))
    return float(np.tanh(daily))


# 语气分桶的标题/正文模板：按 (positive | neutral | negative) 给出可读的英文金融语句，
# 词汇与 lexicon 的正负词表呼应，保证下游极性打分有信号。
_POS_HEADLINES: tuple[str, ...] = (
    "{t} beats earnings estimates as revenue surges to a record high",
    "{t} shares rally after analysts upgrade the stock on strong demand",
    "{t} raises full-year guidance, citing robust growth and rising margins",
    "{t} announces a buyback and dividend hike after a strong quarter",
    "{t} wins major contract, profit outlook improves sharply",
    "{t} stock jumps to a new high on upbeat outlook and accelerating sales",
)
_NEG_HEADLINES: tuple[str, ...] = (
    "{t} plunges after a profit miss and a surprise guidance cut",
    "{t} shares slump as analysts downgrade the stock on weak demand",
    "{t} faces a probe and lawsuit, sending the stock tumbling",
    "{t} warns on falling margins and slowing growth, sales decline",
    "{t} recalls product after defect, profit outlook deteriorates",
    "{t} drops on layoffs and a downbeat forecast amid rising losses",
)
_NEU_HEADLINES: tuple[str, ...] = (
    "{t} holds steady ahead of earnings as investors await guidance",
    "{t} trades flat as the market digests mixed economic data",
    "{t} in focus as the company reshuffles management",
    "{t} maintains its outlook; analysts keep a neutral rating",
    "{t} reports results broadly in line with expectations",
    "{t} unchanged as sector rotation continues across the market",
)
_POS_BODY = (
    "The company reported results that beat consensus, with revenue and profit both "
    "ahead of estimates. Management raised guidance and highlighted strong demand, "
    "record bookings and improving margins. Several analysts upgraded the stock."
)
_NEG_BODY = (
    "The company posted results that missed expectations, with revenue and profit "
    "below estimates. Management cut guidance, citing weak demand, falling margins "
    "and rising costs. Several analysts downgraded the stock and warned on risk."
)
_NEU_BODY = (
    "The company reported results broadly in line with expectations. Management kept "
    "its outlook unchanged and analysts maintained a neutral stance as investors "
    "awaited further guidance on demand and margins."
)


def _bucket(score: float) -> str:
    if score >= 0.18:
        return "positive"
    if score <= -0.18:
        return "negative"
    return "neutral"


class _SyntheticSource(NewsSource):
    """合成来源公共逻辑：按 (ticker, day) 的区间分生成语气一致的标题/正文。

    各具体来源通过 ``name`` / ``style`` / ``base_volume`` / ``publish_hours`` /
    ``availability_lag_minutes`` 差异化报道节奏与可得延迟。
    """

    publish_hours: tuple[int, ...] = (9, 12, 15)
    availability_lag_minutes: int = 5
    raw_sentiment_noise: float = 0.10

    def __init__(self, seed: int = 0) -> None:
        self.seed = int(seed)

    def _n_items(self, ticker: str, day: str) -> int:
        """该来源该 ticker 当日发文条数（按 base_volume 泊松式确定性抽样）。"""
        rng = np.random.default_rng(_stable_seed(self.name, "vol", self.seed, ticker, day))
        lam = max(0.05, float(self.base_volume))
        # 用 Poisson 给出整数条数；clip 上限避免极端值。
        return int(min(rng.poisson(lam), len(self.publish_hours)))

    def fetch(self, tickers: list[str], start: str, end: str) -> list[NewsItem]:
        items: list[NewsItem] = []
        days = _daterange(start, end)
        for ticker in tickers:
            tkr = str(ticker).strip().upper()
            for day in days:
                # 跳过周末（合成层近似交易日；新闻可在非交易日产生但此处简化为工作日）。
                if dt.date.fromisoformat(day).weekday() >= 5:
                    continue
                n = self._n_items(tkr, day)
                if n <= 0:
                    continue
                regime = _regime_score(tkr, day)
                for k in range(n):
                    items.append(self._make_item(tkr, day, k, regime))
        log.debug("%s 合成 %d 条新闻（tickers=%d, days=%d）", self.name, len(items), len(tickers), len(days))
        return items

    def _make_item(self, ticker: str, day: str, k: int, regime: float) -> NewsItem:
        rng = np.random.default_rng(_stable_seed(self.name, "item", self.seed, ticker, day, k))
        # 单条语气 = 区间先验 + 条目噪声，再分桶。
        tone = float(np.tanh(regime + rng.normal(0.0, 0.35)))
        bucket = _bucket(tone)
        if bucket == "positive":
            head_pool, body = _POS_HEADLINES, _POS_BODY
        elif bucket == "negative":
            head_pool, body = _NEG_HEADLINES, _NEG_BODY
        else:
            head_pool, body = _NEU_HEADLINES, _NEU_BODY
        title = head_pool[int(rng.integers(0, len(head_pool)))].format(t=ticker)

        hour = self.publish_hours[k % len(self.publish_hours)]
        minute = int(rng.integers(0, 60))
        pub = dt.datetime.fromisoformat(f"{day}T{hour:02d}:{minute:02d}:00")
        avail = pub + dt.timedelta(minutes=self.availability_lag_minutes)

        # raw_sentiment：供应商模型回算分（含模型维前视），围绕 tone 加小噪声。
        raw = float(np.clip(tone + rng.normal(0.0, self.raw_sentiment_noise), -1.0, 1.0))
        url = f"https://news.example/{self.name}/{ticker}/{day}/{content_hash(self.name, ticker, day, k, title)[:10]}"
        return NewsItem(
            source=self.name,
            ticker=ticker,
            time_published=pub.isoformat(),
            available_time=avail.isoformat(),
            title=title,
            body=f"{ticker}: {body}",
            url=url,
            raw_sentiment=raw,
        )


class ReutersSource(_SyntheticSource):
    """Reuters 合成来源：高频、简讯式，可得延迟短。"""

    name = "reuters"
    style = "newswire: high-frequency, terse market headlines"
    base_volume = 1.4
    publish_hours = (8, 10, 12, 14, 16)
    availability_lag_minutes = 3


class BloombergSource(_SyntheticSource):
    """Bloomberg 合成来源：终端式，中频、信息密度高。"""

    name = "bloomberg"
    style = "terminal: data-rich market and corporate coverage"
    base_volume = 1.1
    publish_hours = (9, 11, 13, 15)
    availability_lag_minutes = 5


class WsjSource(_SyntheticSource):
    """WSJ 合成来源：偏深度报道，低频、可得延迟长。"""

    name = "wsj"
    style = "publication: lower-frequency, in-depth reporting"
    base_volume = 0.7
    publish_hours = (10, 14)
    availability_lag_minutes = 20


_SOURCE_REGISTRY: dict[str, type[_SyntheticSource]] = {
    "reuters": ReutersSource,
    "bloomberg": BloombergSource,
    "wsj": WsjSource,
}


def make_source(name: str, seed: int = 0) -> NewsSource:
    """按名称构造合成来源（seed 派生该来源的独立确定性流）。"""
    key = str(name).strip().lower()
    if key not in _SOURCE_REGISTRY:
        raise ValueError(f"未知新闻来源: {name!r}，应为 {tuple(_SOURCE_REGISTRY)}")
    # 每个来源用 (全局种子, 来源名) 派生独立子种子，互不串扰且整体可复现。
    return _SOURCE_REGISTRY[key](seed=_stable_seed("source", seed, key))


@dataclass
class MultiSourceNews:
    """多源新闻聚合器：合并 + 去重 + PIT 归一。

    参数：
        sources: 来源名列表（子集，取自 'reuters' | 'bloomberg' | 'wsj'）。
        seed:    全局种子，决定全部合成来源的确定性流。

    去重策略：按 (ticker, time_published, title) 归并；同事件被多家报道时保留
    ``available_time`` 最早的一条（PIT 最保守，最先可得），并记录贡献来源数。
    """

    sources: list[str] = field(default_factory=lambda: list(VALID_SOURCES))
    seed: int = 0

    def __post_init__(self) -> None:
        unknown = [s for s in self.sources if str(s).strip().lower() not in _SOURCE_REGISTRY]
        if unknown:
            raise ValueError(f"未知新闻来源: {unknown}，应为 {tuple(_SOURCE_REGISTRY)}")
        self._sources = [make_source(s, self.seed) for s in self.sources]

    @property
    def lookahead_note(self) -> str:
        """模型维前视警示（透传给 digest / 因子说明）。"""
        return (
            "模型回算值，非该历史时点真实可得：新闻情绪分由供应商当前模型对历史回算，"
            "存在模型维前视；PIT 对齐一律以 available_time <= as_of 为准。"
        )

    def fetch(self, tickers: list[str], start: str, end: str) -> list[NewsItem]:
        merged: dict[tuple[str, str, str], NewsItem] = {}
        for src in self._sources:
            for item in src.fetch(list(tickers), start, end):
                key = item.dedup_key
                cur = merged.get(key)
                if cur is None or item.available_time < cur.available_time:
                    merged[key] = item
        # 归一为 PIT：稳定排序（available_time, ticker, source），保证可复现。
        items = sorted(merged.values(), key=lambda x: (x.available_time, x.ticker, x.source))
        log.info("MultiSourceNews 聚合 %d 条（来源=%s, tickers=%d）",
                 len(items), self.sources, len(tickers))
        return items
