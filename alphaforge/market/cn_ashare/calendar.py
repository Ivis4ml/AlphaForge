"""A 股交易日历（回归验证保留）。

常规交易时段 09:30–11:30 与 13:00–15:00（含午休）。结算锚点为 T+1：买入日映射到次日，
卖出分钟为传入卖点（次日同点）。session_close_minute = 15:00；基准 000300（沪深 300）。
"""

from __future__ import annotations

from alphaforge.core.settlement import SettlementPlan, next_day_map
from alphaforge.market.spec import TradingCalendar

from alphaforge.market.cn_ashare import constants as C


class CnCalendar(TradingCalendar):
    """A 股沪深日历。基准 000300。"""

    benchmark_symbol: str = "000300"

    def session_buckets(self) -> tuple[tuple[str, str, str], ...]:
        return C.SESSION_BUCKETS

    def minute_grid(self, resolution: str) -> tuple[str, ...]:
        """该分辨率下 RTH 的 bar 收盘网格。当前仅 15min 网格（移植自 mfa）。"""
        return C.GRID_TIMES_15MIN

    def is_rth(self, hhmm: str) -> bool:
        """常规交易时段：上午 09:30 < t <= 11:30 或 下午 13:00 < t <= 15:00。"""
        return ("09:30" < hhmm <= "11:30") or ("13:00" < hhmm <= "15:00")

    def session_close_minute(self, resolution: str) -> str:
        """当日收盘 bar 时间。A 股固定 15:00。"""
        return "15:00"

    def settlement_anchor(self, dates: list[str], buy_time: str, sell_time: str) -> SettlementPlan:
        """T+1 锚点：买入日映射到次一交易日，卖点为传入卖点（次日同点）。"""
        return SettlementPlan(
            sell_date_map=next_day_map(dates),
            sell_minute=sell_time,
            mode="next_day_same_time",
            label=f"cn_ashare T+1 buy={buy_time} sell={sell_time}",
        )
