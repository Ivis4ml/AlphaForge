"""A 股市场总规格（回归验证保留，证明 core 移植无回归）。

price_tick=0.01、supports_short=False、has_intraday_close=False、supports_sell_postpone=True（T+1 跌停顺延）。
符号归一为 6 位代码（去交易所前后缀、补零）；基准 000300。
"""

from __future__ import annotations

from alphaforge.market.spec import MarketSpec

from alphaforge.market.cn_ashare.calendar import CnCalendar
from alphaforge.market.cn_ashare.corp_actions import CnCorporateAction
from alphaforge.market.cn_ashare.tradability import CnTradability
from alphaforge.market.cn_ashare.universe import CnUniverse


class CnAShareSpec(MarketSpec):
    """A 股市场规格。"""

    market_id: str = "cn_ashare"
    price_tick: float = 0.01
    supports_short: bool = False
    has_intraday_close: bool = False
    supports_sell_postpone: bool = True

    def __init__(self) -> None:
        super().__init__(
            calendar=CnCalendar(),
            tradability=CnTradability(),
            corporate_action=CnCorporateAction(),
            universe=CnUniverse(),
        )

    def normalize_symbol(self, raw: str) -> str:
        """统一为 6 位代码字符串（去交易所前缀 / 后缀，移植自 mfa schema.normalize_symbol）。"""
        s = str(raw).strip().lower()
        for pre in ("sh", "sz", "bj"):
            if s.startswith(pre):
                s = s[2:]
                break
        s = s.split(".")[0]
        return "".join(ch for ch in s if ch.isdigit()).zfill(6)

    def benchmark_symbols(self) -> list[str]:
        return ["000300"]
