"""统一数据源层（migration.html §05）：合成 / 爬虫 / MCP 同一抽象 + PIT + 内容寻址缓存。

铁律：providers 可依赖 ``alphaforge.core`` / ``alphaforge.market`` / ``alphaforge.config`` +
stdlib + numpy + pandas；不得依赖 ``alphaforge.kernel`` / ``alphaforge.apps``。

- ``registry``      DataSource 协议 + 能力注册表（主备回退 + consistency_peer + 内容寻址缓存）。
- ``synthetic``     确定性合成美股数据源（seeded GBM；DATA_GAP / 公司行动注入），保证可离线运行。
- ``data.panel``    中央面板装配 ``build_panel``。
- ``data.quality``  美股数据清洗质量报告。
- ``sentiment``     美股舆情子系统（新闻源 / 情绪词典 / 情绪因子 / Fear&Greed / news digest）。

注：公共符号采用惰性导出（``__getattr__``），使各子模块（如 ``sentiment``）可独立导入，
不被尚未就绪的兄弟模块的导入失败牵连。
"""

from __future__ import annotations

__all__ = [
    "DataSource",
    "DataSourceRegistry",
    "SourceStatus",
    "ConsistencyResult",
    "ContentAddressedCache",
    "CalibreChangeEvent",
    "SyntheticUsSource",
]

# 惰性导出表：名称 -> (子模块, 属性名)。首次访问时按需导入，避免在包导入期
# 强制加载尚未就绪的兄弟模块（registry / synthetic）。
_EXPORTS: dict[str, tuple[str, str]] = {
    "DataSource": ("alphaforge.providers.registry", "DataSource"),
    "DataSourceRegistry": ("alphaforge.providers.registry", "DataSourceRegistry"),
    "SourceStatus": ("alphaforge.providers.registry", "SourceStatus"),
    "ConsistencyResult": ("alphaforge.providers.registry", "ConsistencyResult"),
    "ContentAddressedCache": ("alphaforge.providers.registry", "ContentAddressedCache"),
    "CalibreChangeEvent": ("alphaforge.providers.registry", "CalibreChangeEvent"),
    "SyntheticUsSource": ("alphaforge.providers.synthetic", "SyntheticUsSource"),
}


def __getattr__(name: str):
    import importlib

    if name in _EXPORTS:
        module_name, attr = _EXPORTS[name]
        return getattr(importlib.import_module(module_name), attr)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)
