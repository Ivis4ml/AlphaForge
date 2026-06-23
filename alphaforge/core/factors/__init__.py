"""因子层：注册表、因子库、横截面标准化、因子 DSL。

对外暴露稳定入口：``FactorSpec`` / ``FactorRegistry`` 元信息契约，以及构建已注册全部
库因子的注册表的工厂。``build_default_registry`` 是 ``library`` 内忠实于源实现的自动注册
入口；``build_registry`` / ``default_registry`` 为其别名，``REGISTRY`` 为惰性单例访问器。
"""

from __future__ import annotations

from alphaforge.core.factors.library import build_default_registry, compute_factor_matrix
from alphaforge.core.factors.registry import FactorRegistry, FactorSpec

__all__ = [
    "FactorSpec",
    "FactorRegistry",
    "build_default_registry",
    "build_registry",
    "default_registry",
    "compute_factor_matrix",
    "REGISTRY",
]

# 单例缓存：避免重复构建（注册表为纯元信息 + 闭包函数，构建无副作用）。
_REGISTRY: FactorRegistry | None = None


def build_registry() -> FactorRegistry:
    """构建并返回注册了全部库因子的新注册表（忠实于 library.build_default_registry）。"""
    return build_default_registry()


def default_registry() -> FactorRegistry:
    """返回库默认注册表的惰性单例（首次调用构建，后续复用同一实例）。"""
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = build_default_registry()
    return _REGISTRY


def __getattr__(name: str):
    # 模块级 REGISTRY 访问器：alphaforge.core.factors.REGISTRY 惰性求值为默认注册表。
    if name == "REGISTRY":
        return default_registry()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
