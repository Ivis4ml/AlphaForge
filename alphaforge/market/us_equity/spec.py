"""美股市场总规格（migration.html §09.1）。

price_tick=0.01、supports_short=True、has_intraday_close=True(T+0)、supports_sell_postpone=False。
符号归一为大写 ticker（复用 core 默认实现）；基准 SPY。
"""

from __future__ import annotations

from alphaforge.core.schema import default_normalize_symbol
from alphaforge.market.spec import MarketSpec

from alphaforge.market.us_equity.calendar import UsCalendar
from alphaforge.market.us_equity.corp_actions import UsCorporateAction
from alphaforge.market.us_equity.tradability import UsTradability
from alphaforge.market.us_equity.universe import UsUniverse


class UsEquitySpec(MarketSpec):
    """美股市场规格。"""

    market_id: str = "us_equity"
    price_tick: float = 0.01
    supports_short: bool = True
    has_intraday_close: bool = True
    supports_sell_postpone: bool = False

    def __init__(self) -> None:
        super().__init__(
            calendar=UsCalendar(),
            tradability=UsTradability(),
            corporate_action=UsCorporateAction(),
            universe=UsUniverse(),
        )

    def normalize_symbol(self, raw: str) -> str:
        """美股 ticker 归一：去空白 / 大写 / 去交易所后缀。"""
        return default_normalize_symbol(raw)

    def benchmark_symbols(self) -> list[str]:
        return ["SPY"]
