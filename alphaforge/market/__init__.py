"""市场适配层：把市场差异收敛到一组协议（MarketSpec 协议族），由 build_panel 与选池注入。

依赖 core，不依赖 kernel / providers（铁律）。新增一个市场 = 新增一个 MarketSpec 子类 + 一行注册。

- ``spec``         协议族 + 全局注册表。
- ``us_equity/``   美股实现（NYSE 日历 / LULD+熔断 / split·div / ADV+PIT 成分 / T+0）。
- ``cn_ashare/``   A 股实现（回归验证保留，证明 core 移植无回归）。
"""

from alphaforge.market.spec import (
    CorporateActionModel,
    MarketSpec,
    TradabilityModel,
    TradableUniverse,
    TradingCalendar,
    get_market,
    list_markets,
    register_market,
)

__all__ = [
    "MarketSpec",
    "TradingCalendar",
    "TradabilityModel",
    "CorporateActionModel",
    "TradableUniverse",
    "register_market",
    "get_market",
    "list_markets",
]

# 注册内置市场（导入即注册）。延迟导入避免循环。
def _bootstrap() -> None:
    try:
        from alphaforge.market.us_equity import register as _reg_us
        _reg_us()
    except Exception:  # pragma: no cover - 实现尚未就绪时不阻断导入
        pass
    try:
        from alphaforge.market.cn_ashare import register as _reg_cn
        _reg_cn()
    except Exception:  # pragma: no cover
        pass


_bootstrap()
