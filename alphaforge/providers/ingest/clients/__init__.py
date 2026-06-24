"""真实数据供应商客户端（实现 ``MinuteProvider`` 协议）+ ``make_provider`` 工厂。

各客户端在用户本机以其 API 密钥运行；本沙箱无网络 / 无密钥，故无密钥时优雅降级
（``available()`` 为 False，``fetch`` 返回 ``FetchResult(status="data_gap")``，绝不抛出 /
绝不伪造数据）。响应解析均拆为纯函数（``_parse_alpaca_bars`` / ``_parse_polygon_aggs`` /
``_parse_av_csv`` 等），可用内嵌样例离线单测。

铁律（与 ``providers`` 包一致）：仅依赖 ``alphaforge.core`` / ``alphaforge.config`` /
``alphaforge.providers.*`` + stdlib + numpy + pandas；``requests`` / ``boto3`` 在方法内
惰性导入（模块顶层不导入），保证离线 / 无可选依赖时仍可 import。

供应商一览（含认证环境变量）：
- ``alpaca``        :class:`AlpacaClient`         ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY
- ``polygon``       :class:`PolygonClient`        POLYGON_API_KEY（flat-file 另需
                                                  POLYGON_S3_ACCESS_KEY_ID / POLYGON_S3_SECRET_ACCESS_KEY）
- ``alpha_vantage`` :class:`AlphaVantageMcpProvider`  经注入的 mcp_call（无环境变量）
- ``mock``          :class:`MockProvider`         离线确定性源，恒可用
"""

from __future__ import annotations

from typing import Any

from alphaforge.providers.ingest.provider import MinuteProvider, MockProvider

from alphaforge.providers.ingest.clients.alpaca import AlpacaClient
from alphaforge.providers.ingest.clients.alpha_vantage import AlphaVantageMcpProvider
from alphaforge.providers.ingest.clients.polygon import PolygonClient

__all__ = [
    "AlpacaClient",
    "PolygonClient",
    "AlphaVantageMcpProvider",
    "make_provider",
]


def make_provider(name: str, **kw: Any) -> MinuteProvider:
    """按名构造分钟线供应商。

    Args:
        name: 供应商名，取自 ``{"alpaca", "polygon", "alpha_vantage", "mock"}``。
        **kw: 透传给对应客户端构造函数的关键字参数，例如：
            ``alpaca``        -> ``key_id`` / ``secret`` / ``feed``
            ``polygon``       -> ``api_key``
            ``alpha_vantage`` -> ``mcp_call``
            ``mock``          -> ``seed`` / ``empty_symbols`` / ``gap_symbols``

    Returns:
        满足 :class:`MinuteProvider` 协议的供应商实例。

    Raises:
        ValueError: ``name`` 不在受支持集合内。
    """
    key = str(name).strip().lower()
    if key == "alpaca":
        return AlpacaClient(**kw)
    if key == "polygon":
        return PolygonClient(**kw)
    if key in ("alpha_vantage", "av", "av_premium"):
        return AlphaVantageMcpProvider(**kw)
    if key == "mock":
        return MockProvider(**kw)
    raise ValueError(
        f"未知供应商 {name!r}，支持：alpaca / polygon / alpha_vantage / mock"
    )
