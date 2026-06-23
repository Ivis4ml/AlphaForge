"""结算锚点契约（core 与 market 的关键边界，migration.html §07）。

A 股把 T+1 隐含在 ``next_map``（每个交易日映射到下一交易日）+ 固定卖点 ``sell_time``。
迁移后提升为日历方法 ``calendar.settlement_anchor(dates, buy_time, sell_time)``，返回一个
``SettlementPlan``：买入日到卖出日的映射 + 解析后的卖出分钟。

- A 股 T+1：``sell_date_map`` = 次日映射，``sell_minute`` = 固定卖点（次日同点）。
- 美股 T+0：``sell_date_map`` = 当日映射（identity），``sell_minute`` = 当日 N bar 后 / 收盘。

``SettlementPlan`` 是纯数据结构，位于 core，由 market 的 calendar 生成、由 core/backtest 消费，
因此 core 不依赖 market（铁律），market 依赖 core（允许）。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SettlementPlan:
    """买入到卖出的结算锚点。

    Attributes:
        sell_date_map: 买入交易日 -> 卖出交易日（A 股 T+1 为次日；美股 T+0 为当日）。
                       未在 map 中的买入日（如样本最后一天无次日）视为无法结算，应被剔除。
        sell_minute: 卖出分钟 HH:MM（在 ``sell_date`` 当天）。
        mode: same_minute | n_minutes_later | end_of_day | next_day_same_time（仅记录用途）。
        label: 人类可读标签，供产物追溯。
    """

    sell_date_map: dict[str, str]
    sell_minute: str
    mode: str = "next_day_same_time"
    label: str = field(default="")

    def sell_date_for(self, buy_date: str) -> str | None:
        return self.sell_date_map.get(buy_date)

    def as_dict(self) -> dict:
        return {"mode": self.mode, "sell_minute": self.sell_minute, "label": self.label,
                "n_buy_dates": len(self.sell_date_map)}


def next_day_map(dates: list[str]) -> dict[str, str]:
    """T+1 风格：每个交易日映射到排序后的下一交易日（A 股语义）。"""
    ds = sorted(dates)
    return {d: ds[i + 1] for i, d in enumerate(ds[:-1])}


def same_day_map(dates: list[str]) -> dict[str, str]:
    """T+0 风格：每个交易日映射到自身（美股日内退出语义）。"""
    return {d: d for d in dates}
