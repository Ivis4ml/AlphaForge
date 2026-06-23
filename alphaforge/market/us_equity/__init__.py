"""美股市场实现（migration.html §09.1）：NYSE 日历 / LULD+熔断 / split·div / ADV+PIT 成分 / T+0。

导入 ``register`` 并调用即把 UsEquitySpec 注册进全局市场注册表。
依赖 core + 本包，不依赖 kernel / providers / apps（铁律）。
"""

from __future__ import annotations


def register() -> None:
    """构造 UsEquitySpec 并注册进 alphaforge.market.spec 的全局注册表。"""
    from alphaforge.market.spec import register_market
    from alphaforge.market.us_equity.spec import UsEquitySpec

    register_market(UsEquitySpec())
