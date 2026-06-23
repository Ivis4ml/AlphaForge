"""robots.txt 合规策略（migration.html §05：compliance = robots 遵守 fail-open 记日志 + crawl-delay）。

设计原则：

- **fail-open**：robots.txt 抓取失败（网络不可达 / 离线 / 超时 / 解析错）一律放行，但记日志。
  本平台默认离线运行，因此正常路径即为 fail-open；联网环境下亦不因 robots 抓取故障阻断采集。
- **never raise**：所有方法吞掉异常并降级，绝不向调用方抛出（采集主流程不应被 robots 检查打断）。
- **crawl-delay**：解析并暴露每域 crawl-delay，供 :class:`RateLimiter` 设置每域最小间隔。
- 抓取结果按域缓存，避免对同一域重复请求 robots.txt。

实现基于 stdlib ``urllib.robotparser``；网络抓取经可注入的 ``opener``（默认 ``urllib.request.urlopen``），
便于离线单测与显式禁网。
"""

from __future__ import annotations

import urllib.error
import urllib.request
import urllib.robotparser
from typing import Callable, Optional
from urllib.parse import urlsplit, urlunsplit

from alphaforge.core.utils import get_logger

log = get_logger("alphaforge.providers.crawlers.robots")

_DEFAULT_UA = "alphaforge-crawler"


class RobotsPolicy:
    """robots.txt 合规策略（fail-open + crawl-delay，绝不抛出）。

    用法::

        policy = RobotsPolicy(user_agent="alphaforge-crawler")
        if policy.can_fetch("https://example.com/data"):
            ...
        delay = policy.crawl_delay("https://example.com/data")  # 喂给 RateLimiter

    Args:
        user_agent: 默认 user-agent（``can_fetch`` 未显式传入时使用）。
        timeout: robots.txt 抓取超时（秒）。
        opener: 可选 ``Callable[[str, float], bytes]``，抓取 robots.txt 原文；默认走 urllib。
            离线 / 单测时可注入桩。
        offline: 显式离线模式。为真时跳过所有网络抓取、直接 fail-open 放行（默认 False，
            但抓取失败同样 fail-open，故离线环境无需显式置位即安全）。
    """

    def __init__(
        self,
        user_agent: str = _DEFAULT_UA,
        timeout: float = 10.0,
        opener: Optional[Callable[[str, float], bytes]] = None,
        offline: bool = False,
    ) -> None:
        self.user_agent = user_agent or _DEFAULT_UA
        self.timeout = float(timeout)
        self._opener = opener
        self.offline = bool(offline)
        # domain(origin) -> RobotFileParser | None（None 表示抓取失败已 fail-open）。
        self._cache: dict[str, Optional[urllib.robotparser.RobotFileParser]] = {}

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    @staticmethod
    def _origin(url: str) -> Optional[str]:
        """提取 scheme://netloc（robots.txt 按 origin 划分）。无法解析返回 None。"""
        try:
            parts = urlsplit(url)
        except Exception:  # noqa: BLE001
            return None
        if not parts.scheme or not parts.netloc:
            return None
        return urlunsplit((parts.scheme, parts.netloc, "", "", ""))

    def _fetch_robots_text(self, robots_url: str) -> Optional[str]:
        """抓取 robots.txt 原文；失败 / 离线返回 None（fail-open）。绝不抛出。"""
        if self.offline:
            log.info("离线模式：跳过 robots.txt 抓取，fail-open 放行 %s", robots_url)
            return None
        try:
            if self._opener is not None:
                raw = self._opener(robots_url, self.timeout)
            else:
                with urllib.request.urlopen(robots_url, timeout=self.timeout) as resp:  # noqa: S310
                    raw = resp.read()
            if isinstance(raw, bytes):
                return raw.decode("utf-8", errors="replace")
            return str(raw)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            log.info("robots.txt 抓取失败（fail-open 放行）：%s：%s", robots_url, exc)
            return None
        except Exception as exc:  # noqa: BLE001 任何意外亦 fail-open，绝不抛出
            log.warning("robots.txt 抓取意外失败（fail-open 放行）：%s：%s", robots_url, exc)
            return None

    def _parser_for(self, url: str) -> Optional[urllib.robotparser.RobotFileParser]:
        """返回某 url 所属 origin 的已解析 robots 解析器；抓取失败返回 None（fail-open）。"""
        origin = self._origin(url)
        if origin is None:
            return None
        if origin in self._cache:
            return self._cache[origin]
        text = self._fetch_robots_text(origin + "/robots.txt")
        parser: Optional[urllib.robotparser.RobotFileParser]
        if text is None:
            parser = None  # fail-open 哨兵
        else:
            parser = urllib.robotparser.RobotFileParser()
            try:
                parser.parse(text.splitlines())
            except Exception as exc:  # noqa: BLE001 解析失败亦 fail-open
                log.info("robots.txt 解析失败（fail-open 放行）：%s：%s", origin, exc)
                parser = None
        self._cache[origin] = parser
        return parser

    # ------------------------------------------------------------------
    # 公共 API
    # ------------------------------------------------------------------
    def can_fetch(self, url: str, user_agent: Optional[str] = None) -> bool:
        """是否允许抓取 url。抓取 / 解析 robots 失败或无法判定时 fail-open 放行。绝不抛出。"""
        ua = user_agent or self.user_agent
        parser = self._parser_for(url)
        if parser is None:
            return True  # fail-open
        try:
            return bool(parser.can_fetch(ua, url))
        except Exception as exc:  # noqa: BLE001
            log.info("robots can_fetch 判定失败（fail-open 放行）：%s：%s", url, exc)
            return True

    def crawl_delay(self, url: str, user_agent: Optional[str] = None) -> Optional[float]:
        """返回某 url 所属域对本 user-agent 的 crawl-delay（秒）；无 / 不可判定返回 None。"""
        ua = user_agent or self.user_agent
        parser = self._parser_for(url)
        if parser is None:
            return None
        try:
            delay = parser.crawl_delay(ua)
            return float(delay) if delay is not None else None
        except Exception:  # noqa: BLE001 老版本无 crawl_delay 或解析异常
            return None

    def request_rate(self, url: str, user_agent: Optional[str] = None):
        """返回 robots Request-rate（requests, seconds 命名元组）或 None。绝不抛出。"""
        ua = user_agent or self.user_agent
        parser = self._parser_for(url)
        if parser is None:
            return None
        try:
            return parser.request_rate(ua)
        except Exception:  # noqa: BLE001
            return None
