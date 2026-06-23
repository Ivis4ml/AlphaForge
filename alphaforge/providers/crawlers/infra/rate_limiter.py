"""统一令牌桶限速器（migration.html §05：rate_budget = qps + burst + 每域最小间隔）。

合并原 ``mfa/crawler`` 两处限速逻辑为单一限速器：

1. ``market_fetch.py`` 的直接 qps 限速（``time.sleep(1/qps)`` + 抖动），用于无密钥源顺序请求。
2. 重型采集设施的令牌桶（全局突发容量 + 稳态补充速率），用于多域并发抓取。

合并后语义：

- **全局令牌桶**：以 ``qps`` 速率补充令牌、桶容量 ``burst``，允许短时突发但长期平均不超 ``qps``。
- **每域最小间隔**：同一 domain 两次 ``acquire`` 之间至少间隔 ``per_domain_min_interval`` 秒
  （礼貌抓取 / 规避单域触发风控）；不同域互不影响。
- 线程安全：内部单锁保护桶状态与每域时间戳；``acquire`` 阻塞最小必要时间后返回。

纯 stdlib（time / threading），无网络、无可选依赖，可离线导入与运行。
"""

from __future__ import annotations

import threading
import time
from typing import Optional

from alphaforge.core.utils import get_logger

log = get_logger("alphaforge.providers.crawlers.rate_limiter")


class RateLimiter:
    """线程安全的统一限速器：全局令牌桶 + 每域最小间隔。

    用法::

        rl = RateLimiter(qps=5.0, burst=10, per_domain_min_interval=0.2)
        rl.acquire("example.com")   # 取一枚令牌；必要时阻塞
        rl.acquire("example.com")   # 同域两次至少间隔 0.2s

    Attributes:
        qps: 全局稳态补充速率（令牌 / 秒）。必须 > 0。
        burst: 桶容量（最大可累积令牌数），决定突发上限。
        per_domain_min_interval: 同一 domain 相邻两次 acquire 的最小间隔（秒）。
    """

    def __init__(
        self,
        qps: float = 3.0,
        burst: Optional[int] = None,
        per_domain_min_interval: float = 0.0,
        time_source=time.monotonic,
        sleep=time.sleep,
    ) -> None:
        if qps <= 0:
            raise ValueError(f"qps 必须为正，收到 {qps}")
        self.qps = float(qps)
        # burst 默认取 ceil(qps) 且至少 1，给一拍突发余量。
        self.burst = int(burst) if burst is not None else max(1, int(self.qps + 0.999))
        if self.burst < 1:
            raise ValueError(f"burst 必须 >= 1，收到 {self.burst}")
        self.per_domain_min_interval = max(0.0, float(per_domain_min_interval))

        # 可注入的时间 / 睡眠源，便于离线确定性单测（默认真实时钟）。
        self._now = time_source
        self._sleep = sleep

        self._lock = threading.Lock()
        # 令牌桶：初始装满，允许首批突发。
        self._tokens: float = float(self.burst)
        self._last_refill: float = self._now()
        # 每域最近一次放行时刻（monotonic）。
        self._domain_last: dict[str, float] = {}

    # ------------------------------------------------------------------
    # 内部：令牌补充
    # ------------------------------------------------------------------
    def _refill_locked(self, now: float) -> None:
        """按经过时间补充令牌（须持锁调用）。"""
        elapsed = now - self._last_refill
        if elapsed > 0:
            self._tokens = min(float(self.burst), self._tokens + elapsed * self.qps)
            self._last_refill = now

    def _wait_for_token_locked(self) -> float:
        """计算并消费一枚令牌，返回为补足令牌需睡眠的秒数（持锁计算，睡眠在锁外执行）。"""
        now = self._now()
        self._refill_locked(now)
        if self._tokens >= 1.0:
            self._tokens -= 1.0
            return 0.0
        # 令牌不足：等待补足一枚所需时间，预扣令牌（记为负，睡眠后即归零）。
        deficit = 1.0 - self._tokens
        wait = deficit / self.qps
        self._tokens -= 1.0  # 预扣：睡眠后该令牌已"产出"
        self._last_refill = now  # 锚定补充基准，避免重复计时
        return wait

    def _domain_wait_locked(self, domain: Optional[str], now: float) -> float:
        """计算每域最小间隔需额外睡眠的秒数，并登记本次放行时刻（持锁）。"""
        if not domain or self.per_domain_min_interval <= 0:
            return 0.0
        last = self._domain_last.get(domain)
        wait = 0.0
        if last is not None:
            elapsed = now - last
            if elapsed < self.per_domain_min_interval:
                wait = self.per_domain_min_interval - elapsed
        # 登记的放行时刻 = 当前 + 域等待（即本次实际放行时刻），保证后续间隔正确。
        self._domain_last[domain] = now + wait
        return wait

    # ------------------------------------------------------------------
    # 公共 API
    # ------------------------------------------------------------------
    def acquire(self, domain: Optional[str] = None) -> float:
        """取一枚令牌；必要时阻塞最小时间。返回实际阻塞秒数。

        阻塞时间 = max(令牌桶等待, 每域最小间隔等待)。``domain`` 为 None 时仅受全局桶约束。
        """
        with self._lock:
            token_wait = self._wait_for_token_locked()
            now = self._now()
            domain_wait = self._domain_wait_locked(domain, now)
        wait = max(token_wait, domain_wait)
        if wait > 0:
            self._sleep(wait)
        return wait

    def try_acquire(self, domain: Optional[str] = None) -> bool:
        """非阻塞尝试：令牌充足且未违反每域间隔则消费并返回 True，否则不消费返回 False。"""
        with self._lock:
            now = self._now()
            self._refill_locked(now)
            if self._tokens < 1.0:
                return False
            if domain and self.per_domain_min_interval > 0:
                last = self._domain_last.get(domain)
                if last is not None and (now - last) < self.per_domain_min_interval:
                    return False
            self._tokens -= 1.0
            if domain:
                self._domain_last[domain] = now
            return True

    def available_tokens(self) -> float:
        """当前可用令牌数（补充后快照，仅供观测 / 诊断）。"""
        with self._lock:
            self._refill_locked(self._now())
            return self._tokens
