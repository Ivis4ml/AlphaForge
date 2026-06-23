"""美股交易日历（migration.html §09.1）。

NYSE / Nasdaq 常规交易时段 09:30–16:00 ET；半日提前 13:00 收盘（近似，见 constants）。
结算锚点为 T+0（日内平仓）：买入日映射到自身，卖出分钟默认为传入卖点；可请求 end_of_day
退出锚点（卖点 = 当日最后一根 bar 收盘）。
"""

from __future__ import annotations

from alphaforge.core.settlement import SettlementPlan, same_day_map
from alphaforge.market.spec import TradingCalendar

from alphaforge.market.us_equity import constants as C


class UsCalendar(TradingCalendar):
    """美股 NYSE/Nasdaq 日历。基准 SPY。"""

    benchmark_symbol: str = "SPY"

    def session_buckets(self) -> tuple[tuple[str, str, str], ...]:
        return C.SESSION_BUCKETS

    def minute_grid(self, resolution: str) -> tuple[str, ...]:
        """该分辨率下 RTH 的 bar 收盘网格。1min 返回逐分钟网格，其余返回粗网格（15min 等价）。"""
        if str(resolution) == "1min":
            return C.GRID_1MIN
        return C.COARSE_GRID

    def is_rth(self, hhmm: str) -> bool:
        """常规交易时段：09:30 < bar 收盘戳 <= 16:00（开盘瞬时 09:30 无收盘戳，盘后均 False）。"""
        return "09:30" < hhmm <= "16:00"

    def session_close_minute(self, resolution: str) -> str:
        """当日最后一根 bar 收盘时间（取该分辨率网格的末元素，常规日为 16:00）。"""
        grid = self.minute_grid(resolution)
        return grid[-1] if grid else "16:00"

    def settlement_anchor(self, dates: list[str], buy_time: str, sell_time: str) -> SettlementPlan:
        """T+0 日内平仓锚点。

        买入日映射到自身（same_day_map），卖出分钟为传入卖点 ``sell_time``。
        若 ``sell_time`` 恰为当日收盘（== session_close_minute），mode 记为 ``end_of_day``，
        否则记为 ``intraday_close``。调用方若要显式请求收盘退出，见 ``end_of_day_anchor``。
        """
        close_minute = self.session_close_minute("1min")
        mode = "end_of_day" if sell_time >= close_minute else "intraday_close"
        return SettlementPlan(
            sell_date_map=same_day_map(dates),
            sell_minute=sell_time,
            mode=mode,
            label=f"us_equity T+0 buy={buy_time} sell={sell_time}",
        )

    def end_of_day_anchor(self, dates: list[str], buy_time: str,
                          resolution: str = "1min") -> SettlementPlan:
        """显式收盘退出锚点：卖点 = 当日最后一根 bar 收盘（end_of_day）。"""
        sell_minute = self.session_close_minute(resolution)
        return SettlementPlan(
            sell_date_map=same_day_map(dates),
            sell_minute=sell_minute,
            mode="end_of_day",
            label=f"us_equity T+0 buy={buy_time} sell=close({sell_minute})",
        )
