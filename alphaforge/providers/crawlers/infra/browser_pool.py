"""Playwright 浏览器池占位（migration.html §05：browser_pool ← Crawler/ Playwright）。

铁律：**导入本模块不得要求安装 Playwright**。Playwright 是重型可选依赖（动态采集 / JS 渲染页 /
验证码处理才需要），平台默认离线无此依赖。因此：

- ``available()`` 仅探测 playwright 是否可导入，不真正启动浏览器，安全可在任何环境调用。
- ``BrowserPool`` 可被构造与查询；只有在真正进入上下文（``with pool.page() as page``）且
  Playwright 缺失时，才抛出清晰的 :class:`PlaywrightUnavailable`，指引安装。

如此，依赖浏览器池的高层代码可在离线环境优雅降级（先 ``available()`` 探测再决定走 Playwright 还是
HTTP / 合成路径），而非在导入期崩溃。
"""

from __future__ import annotations

import importlib.util
import threading
from contextlib import contextmanager
from typing import Iterator, Optional

from alphaforge.core.utils import get_logger

log = get_logger("alphaforge.providers.crawlers.browser_pool")


class PlaywrightUnavailable(RuntimeError):
    """请求使用浏览器池，但 Playwright 未安装 / 不可用。"""


_INSTALL_HINT = (
    "Playwright 未安装，无法使用浏览器池。动态页 / JS 渲染 / 验证码采集需安装：\n"
    "    pip install playwright && python -m playwright install chromium\n"
    "离线 / 无 Playwright 环境请改走 HTTP / 合成数据路径（先调用 BrowserPool.available() 探测）。"
)


class BrowserPool:
    """Playwright 浏览器上下文池（瘦占位实现）。

    无 Playwright 亦可导入与构造；只有真正取用上下文时才要求 Playwright。

    用法::

        if BrowserPool.available():
            with BrowserPool(max_contexts=2).page() as page:
                page.goto(url)   # 仅在已装 Playwright 时执行
        else:
            ...  # 降级到 HTTP / 合成

    Args:
        max_contexts: 池内最大并发上下文数（占位实现仅记录，不做真实复用）。
        headless: 是否无头模式（占位实现仅记录）。
    """

    def __init__(self, max_contexts: int = 2, headless: bool = True) -> None:
        self.max_contexts = int(max_contexts)
        self.headless = bool(headless)
        self._lock = threading.Lock()
        self._playwright = None  # 真实接入 Playwright 时持有的 driver 句柄

    # ------------------------------------------------------------------
    # 可用性探测（安全：不启动浏览器，不要求已安装）
    # ------------------------------------------------------------------
    @staticmethod
    def available() -> bool:
        """Playwright 是否可导入（可用）。不启动浏览器、不抛出，可在任何环境调用。"""
        try:
            return importlib.util.find_spec("playwright") is not None
        except Exception:  # noqa: BLE001 find_spec 在异常 sys.path 下可能抛错
            return False

    def _require(self) -> None:
        """断言 Playwright 可用，否则抛出带安装指引的清晰错误。"""
        if not self.available():
            log.warning("浏览器池被请求但 Playwright 不可用，抛出 PlaywrightUnavailable")
            raise PlaywrightUnavailable(_INSTALL_HINT)

    # ------------------------------------------------------------------
    # 上下文管理（仅在 Playwright 可用时可进入）
    # ------------------------------------------------------------------
    @contextmanager
    def page(self, url: Optional[str] = None) -> Iterator[object]:
        """获取一个浏览器页面上下文。

        无 Playwright 时立即抛 :class:`PlaywrightUnavailable`（不静默返回 None，避免下游 NPE）。
        真实接入 Playwright 的实现应在此 launch / new_context / new_page 并在退出时归还。
        """
        self._require()
        # 真实实现（已装 Playwright）：在此创建并管理上下文。占位实现到此即报缺。
        raise PlaywrightUnavailable(
            _INSTALL_HINT + "\n（当前为瘦占位实现：检测到 Playwright 但真实启动逻辑尚未接入。）"
        )
        yield None  # pragma: no cover - 使本函数成为生成器（contextmanager 要求）

    def __enter__(self) -> "BrowserPool":
        self._require()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.close()
        return False

    def close(self) -> None:
        """释放底层 Playwright 资源（占位实现无资源可释放）。绝不抛出。"""
        with self._lock:
            self._playwright = None
