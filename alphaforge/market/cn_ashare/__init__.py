"""A 股市场实现（回归验证保留，证明 core 移植无回归）。

自 minute_factor_agent/mfa 的限价 / 选池 / 复权 / 日历语义移植。
导入 ``register`` 并调用即把 CnAShareSpec 注册进全局市场注册表。
依赖 core + 本包，不依赖 kernel / providers / apps（铁律）。
"""

from __future__ import annotations


def register() -> None:
    """构造 CnAShareSpec 并注册进 alphaforge.market.spec 的全局注册表。"""
    from alphaforge.market.spec import register_market
    from alphaforge.market.cn_ashare.spec import CnAShareSpec

    register_market(CnAShareSpec())
