"""MarketSpec 协议族（migration.html §07/§09）。

市场规则收敛到五个协议，由 ``build_panel`` 与选池注入；搜索 / 回测 / 因子 / 治理对市场无关。

- ``TradingCalendar``      交易日历：session 划分、分钟网格、RTH、结算锚点、基准。
- ``TradabilityModel``     可交易性：把涨跌停封板 / LULD / 熔断归约到 buy_ok/sell_ok/is_tradable。
- ``CorporateActionModel`` 公司行动：复权因子 / 前收盘（A 股后复权比值；美股 split·div 累乘）。
- ``TradableUniverse``     选池：成分史 + ADV + 风险剔除 + 借券可得。
- ``MarketSpec``           市场总规格：组合上述四者 + 标量属性 + 符号归一。

依赖 core（SettlementPlan / schema），不依赖任何上层。
"""

from __future__ import annotations

import abc

import pandas as pd

from alphaforge.core.schema import default_normalize_symbol
from alphaforge.core.settlement import SettlementPlan


class TradingCalendar(abc.ABC):
    """交易日历协议。"""

    benchmark_symbol: str = "SPY"

    @abc.abstractmethod
    def session_buckets(self) -> tuple[tuple[str, str, str], ...]:
        """返回 ((start_hhmm, end_hhmm, bucket_name), ...)，按 bar 收盘时间归类。"""

    def session_bucket_of(self, hhmm: str) -> str:
        for start, end, name in self.session_buckets():
            if start < hhmm <= end:
                return name
        # 落在所有桶之外（盘前 / 盘后）返回第一个桶名作兜底。
        return self.session_buckets()[0][2]

    @abc.abstractmethod
    def minute_grid(self, resolution: str) -> tuple[str, ...]:
        """该分辨率（1min / 15min …）下 RTH 的 bar 收盘时间网格。"""

    @abc.abstractmethod
    def is_rth(self, hhmm: str) -> bool:
        """该分钟是否处于常规交易时段（regular trading hours）。"""

    @abc.abstractmethod
    def settlement_anchor(self, dates: list[str], buy_time: str, sell_time: str) -> SettlementPlan:
        """据交易日列表与买卖时点构造结算锚点（取代 A 股隐式 next_map + 固定卖点）。"""

    @abc.abstractmethod
    def session_close_minute(self, resolution: str) -> str:
        """该分辨率下当日最后一个 bar 收盘时间（end_of_day 退出锚点解析用）。"""


class TradabilityModel(abc.ABC):
    """可交易性协议：写入 limit_up/down · is_limit_* · buy_ok · sell_ok · is_tradable · halt_*。"""

    @abc.abstractmethod
    def attach_flags(self, panel: pd.DataFrame, ctx: dict | None = None) -> pd.DataFrame:
        """就地补齐可交易性列并返回面板。``ctx`` 可携带市场级 halt 时段（熔断广播）等。"""


class CorporateActionModel(abc.ABC):
    """公司行动协议：生成 adj_factor / close_adj 与前收盘（限价 / 熔断基准）。事件集版本固化。"""

    @abc.abstractmethod
    def adjust(self, daily: pd.DataFrame, actions: pd.DataFrame | None = None) -> pd.DataFrame:
        """返回 [symbol, trade_date, adj_factor, prev_close_raw]。

        Args:
            daily: 未复权日线 [symbol, trade_date, open, high, low, close, volume, amount]。
            actions: 公司行动事件 [symbol, ex_date, split_ratio, cash_div]（版本固化；None 时退化为无行动）。
        """


class TradableUniverse(abc.ABC):
    """选池协议：逐日成分（survivorship-free）+ ADV + 风险剔除 + 借券可得。"""

    @abc.abstractmethod
    def select(self, dates: list[str], ctx: dict | None = None) -> tuple[list[str], dict]:
        """返回 (universe_symbols, selection_info)。"""


class MarketSpec(abc.ABC):
    """市场总规格。子类提供四个协议实现与标量属性。"""

    #: 全局唯一市场标识（注册表主键，写入缓存键前缀）。
    market_id: str = "abstract"
    #: 最小报价单位。
    price_tick: float = 0.01
    #: 是否支持做空。
    supports_short: bool = False
    #: 是否支持日内平仓（T+0）。
    has_intraday_close: bool = False
    #: 是否支持卖点封板顺延（A 股 True；美股 False）。
    supports_sell_postpone: bool = True

    def __init__(self, calendar: TradingCalendar, tradability: TradabilityModel,
                 corporate_action: CorporateActionModel, universe: TradableUniverse) -> None:
        self.calendar = calendar
        self.tradability = tradability
        self.corporate_action = corporate_action
        self.universe = universe

    def normalize_symbol(self, raw: str) -> str:
        """符号归一单点收敛（缓存键 / 合并键统一）。默认美股 ticker 风格；A 股覆盖为 zfill(6)。"""
        return default_normalize_symbol(raw)

    def benchmark_symbols(self) -> list[str]:
        """基准指数 / ETF（beta 归因、超额）。"""
        return [self.calendar.benchmark_symbol]

    def as_dict(self) -> dict:
        return {
            "market_id": self.market_id,
            "price_tick": self.price_tick,
            "supports_short": self.supports_short,
            "has_intraday_close": self.has_intraday_close,
            "supports_sell_postpone": self.supports_sell_postpone,
            "benchmark": self.benchmark_symbols(),
        }


# --- 全局注册表（新增市场 = 新增一个 MarketSpec 子类 + 一行注册） -----------------
_REGISTRY: dict[str, MarketSpec] = {}


def register_market(spec: MarketSpec) -> None:
    _REGISTRY[spec.market_id] = spec


def get_market(market_id: str) -> MarketSpec:
    if market_id not in _REGISTRY:
        raise KeyError(f"未注册的市场: {market_id}；已注册: {list(_REGISTRY)}")
    return _REGISTRY[market_id]


def list_markets() -> list[str]:
    return sorted(_REGISTRY)
