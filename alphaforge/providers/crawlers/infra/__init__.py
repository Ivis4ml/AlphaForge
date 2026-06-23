"""采集基础设施（migration.html §05：browser_pool · rate_limiter · robots · scheduler）。

每个模块均为纯 stdlib（time / threading / urllib），可独立导入，不引入网络或可选依赖。
"""

from __future__ import annotations

__all__ = ["RateLimiter", "CrawlScheduler", "CrawlTask", "RobotsPolicy", "BrowserPool"]

_EXPORTS: dict[str, tuple[str, str]] = {
    "RateLimiter": ("alphaforge.providers.crawlers.infra.rate_limiter", "RateLimiter"),
    "CrawlScheduler": ("alphaforge.providers.crawlers.infra.scheduler", "CrawlScheduler"),
    "CrawlTask": ("alphaforge.providers.crawlers.infra.scheduler", "CrawlTask"),
    "RobotsPolicy": ("alphaforge.providers.crawlers.infra.robots", "RobotsPolicy"),
    "BrowserPool": ("alphaforge.providers.crawlers.infra.browser_pool", "BrowserPool"),
}


def __getattr__(name: str):
    import importlib

    if name in _EXPORTS:
        module_name, attr = _EXPORTS[name]
        return getattr(importlib.import_module(module_name), attr)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)
