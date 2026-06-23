"""内置重型爬虫子系统（migration.html §05：providers/crawlers/ 一等子系统）。

由 ``mfa/crawler``（cls · market_fetch · freshness）与独立 Crawler/ 的重型采集设施合并而来。
本包仅提供供应商无关的采集基础设施与离线可运行的抓取器范式，遵守以下铁律：

- 仅依赖 ``alphaforge.core`` / ``alphaforge.config`` / ``alphaforge.providers.*`` + stdlib + numpy + pandas；
  不依赖 ``alphaforge.kernel`` / ``alphaforge.market`` / ``alphaforge.apps``。
- 导入期不要求 playwright / requests（可选依赖在使用点惰性探测，缺失则降级）。
- 一切可离线导入与运行：网络路径被守护，缺网降级为 DATA_GAP，绝不在导入或离线调用时抛错。

子模块：

- ``infra.rate_limiter``   统一令牌桶限速（全局 qps + burst + 每域最小间隔）。
- ``infra.scheduler``      连续失败熔断 + cancel_check + captcha defer 的任务调度。
- ``infra.robots``         robots.txt 合规（fail-open 记日志 + crawl-delay）。
- ``infra.browser_pool``   Playwright 浏览器池占位（无 Playwright 亦可导入）。
- ``fetchers``            抓取器协议 + 合成 / 占位实现（freshness 离线可跑）。

公共符号惰性导出，使各子模块可独立导入，不被兄弟模块的可选依赖牵连。
"""

from __future__ import annotations

__all__ = [
    "RateLimiter",
    "CrawlScheduler",
    "RobotsPolicy",
    "BrowserPool",
    "Fetcher",
    "SyntheticUsMinuteFetcher",
    "PlaceholderFetcher",
]

_EXPORTS: dict[str, tuple[str, str]] = {
    "RateLimiter": ("alphaforge.providers.crawlers.infra.rate_limiter", "RateLimiter"),
    "CrawlScheduler": ("alphaforge.providers.crawlers.infra.scheduler", "CrawlScheduler"),
    "RobotsPolicy": ("alphaforge.providers.crawlers.infra.robots", "RobotsPolicy"),
    "BrowserPool": ("alphaforge.providers.crawlers.infra.browser_pool", "BrowserPool"),
    "Fetcher": ("alphaforge.providers.crawlers.fetchers", "Fetcher"),
    "SyntheticUsMinuteFetcher": ("alphaforge.providers.crawlers.fetchers", "SyntheticUsMinuteFetcher"),
    "PlaceholderFetcher": ("alphaforge.providers.crawlers.fetchers", "PlaceholderFetcher"),
}


def __getattr__(name: str):
    import importlib

    if name in _EXPORTS:
        module_name, attr = _EXPORTS[name]
        return getattr(importlib.import_module(module_name), attr)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)
