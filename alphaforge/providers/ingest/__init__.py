"""可续传分钟线回填框架（migration.html §05：真实美股 1min 历史回填，2015+）。

本子包把"取数"与"取数源"解耦：``Ingester`` 负责调度、限速、可续传与 DATA_GAP 记账，
真正的拉取交给可插拔的 ``MinuteProvider``（协议契约）。据此可在离线（``MockProvider``）与
真实供应商（Alpaca / Polygon / Alpha Vantage 付费档）之间切换而不改调度逻辑。

铁律（与 ``providers`` 包一致）：仅依赖 ``alphaforge.core`` / ``alphaforge.config`` /
``alphaforge.providers.*`` + stdlib + numpy + pandas；不得依赖 ``alphaforge.kernel`` /
``alphaforge.apps`` / ``alphaforge.market``。

- ``provider``   ``MinuteProvider`` 协议 + ``FetchResult`` + 离线确定性 ``MockProvider``。
- ``ingester``   ``Ingester`` 调度器（symbols × months 工作集、可续传、退避重试、进度回调）。
- ``universe``   标的池（指数 ETF + 大盘股精选集 + 指数成分加载）。

公共符号采用惰性导出（``__getattr__``），使各子模块可独立导入，不被尚未就绪的兄弟模块牵连
（特别是 ``ingester`` 惰性依赖并行构建中的 ``providers.db.minute_db``）。
"""

from __future__ import annotations

__all__ = [
    "FetchResult",
    "MinuteProvider",
    "MockProvider",
    "Ingester",
    "months",
    "load_universe",
    "dump_universe_csv",
    "INDEX_ETFS",
    "MEGA_CAPS",
]

# 惰性导出表：名称 -> (子模块, 属性名)。首次访问时按需导入。
_EXPORTS: dict[str, tuple[str, str]] = {
    "FetchResult": ("alphaforge.providers.ingest.provider", "FetchResult"),
    "MinuteProvider": ("alphaforge.providers.ingest.provider", "MinuteProvider"),
    "MockProvider": ("alphaforge.providers.ingest.provider", "MockProvider"),
    "Ingester": ("alphaforge.providers.ingest.ingester", "Ingester"),
    "months": ("alphaforge.providers.ingest.ingester", "months"),
    "load_universe": ("alphaforge.providers.ingest.universe", "load_universe"),
    "dump_universe_csv": ("alphaforge.providers.ingest.universe", "dump_universe_csv"),
    "INDEX_ETFS": ("alphaforge.providers.ingest.universe", "INDEX_ETFS"),
    "MEGA_CAPS": ("alphaforge.providers.ingest.universe", "MEGA_CAPS"),
}


def __getattr__(name: str):
    import importlib

    if name in _EXPORTS:
        module_name, attr = _EXPORTS[name]
        return getattr(importlib.import_module(module_name), attr)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)
