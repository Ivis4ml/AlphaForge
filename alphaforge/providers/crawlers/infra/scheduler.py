"""采集任务调度器（migration.html §05：连续失败熔断 + cancel_check + captcha defer）。

承接 ``mfa/crawler`` 的稳健性约定，集中为可复用调度器：

- **连续失败熔断**：连续 ``circuit_threshold`` 个任务失败即跳闸（open），后续任务不再执行而记为
  deferred（停止 / 推迟）。任一任务成功即重置连续失败计数（关闸）。
- **cancel_check 协作中止**：每个任务执行前后检查 ``cancel_check()``；返回真即停止整轮，
  未执行任务记为 deferred（对应 ``market_fetch`` 的 ``cancelled`` 语义）。
- **captcha defer 钩子**：任务可抛 :class:`CaptchaRequired`，或 ``captcha_check(result)`` 判定遇验证码；
  命中即把该任务记为 deferred（交人工 / 浏览器池处理），不计入连续失败（验证码非源故障）。

返回结构化运行汇总 ``{ok, done, failed, deferred, ...}``，与原抓取器 status 风格一致。
纯 stdlib，无网络，可离线运行。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from alphaforge.core.utils import get_logger

log = get_logger("alphaforge.providers.crawlers.scheduler")


class CaptchaRequired(Exception):
    """任务执行中遇到验证码 / 人机校验，请求 defer（不计入连续失败）。"""


@dataclass
class CrawlTask:
    """单个采集任务。

    Attributes:
        name: 任务标识（写入汇总，便于定位）。
        run: 无参可调用，执行实际抓取，返回任意结果（成功）或抛异常（失败）。
        domain: 可选所属域（仅用于日志 / 汇总归类）。
    """

    name: str
    run: Callable[[], Any]
    domain: Optional[str] = None


@dataclass
class _TaskOutcome:
    name: str
    state: str  # done | failed | deferred
    detail: str = ""
    result: Any = field(default=None, repr=False)


class CrawlScheduler:
    """连续失败熔断 + 协作中止 + 验证码推迟的任务调度器。

    用法::

        sched = CrawlScheduler(circuit_threshold=3)
        summary = sched.run([CrawlTask("a", fn_a), CrawlTask("b", fn_b)],
                            cancel_check=lambda: stop_flag.is_set())

    Args (构造):
        circuit_threshold: 连续失败达到此数即跳闸（停止 / 推迟剩余任务）。<=0 关闭熔断。
        captcha_check: 可选 ``Callable[[Any], bool]``，对任务结果判定是否遇验证码（除抛
            :class:`CaptchaRequired` 外的旁路判据）。
    """

    def __init__(
        self,
        circuit_threshold: int = 3,
        captcha_check: Optional[Callable[[Any], bool]] = None,
    ) -> None:
        self.circuit_threshold = int(circuit_threshold)
        self.captcha_check = captcha_check

    def run(
        self,
        tasks: list[CrawlTask],
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> dict:
        """顺序执行任务，返回结构化运行汇总。

        Returns:
            ``{ok, status, n_total, done, failed, deferred, consecutive_failures,
            circuit_open, cancelled, results, note}``。
            ``ok`` 为真当且仅当无任务失败、熔断未跳闸、未被取消。
        """
        tasks = list(tasks)
        outcomes: list[_TaskOutcome] = []
        consecutive_failures = 0
        circuit_open = False
        cancelled = False

        for idx, task in enumerate(tasks):
            # --- 取消检查（任务执行前）---
            if cancel_check is not None:
                try:
                    if cancel_check():
                        cancelled = True
                except Exception as exc:  # noqa: BLE001 cancel_check 自身异常视为请求中止
                    log.warning("cancel_check 抛错，按请求中止处理：%s", exc)
                    cancelled = True
            if cancelled:
                outcomes.append(_TaskOutcome(task.name, "deferred", "已取消，未执行"))
                continue

            # --- 熔断已跳闸：剩余任务一律推迟 ---
            if circuit_open:
                outcomes.append(_TaskOutcome(task.name, "deferred", "连续失败熔断已跳闸，推迟"))
                continue

            # --- 执行任务 ---
            try:
                result = task.run()
            except CaptchaRequired as exc:
                # 验证码：推迟交人工 / 浏览器池，不计入连续失败。
                log.info("任务 %s 遇验证码，推迟（defer）：%s", task.name, exc)
                outcomes.append(_TaskOutcome(task.name, "deferred", f"captcha defer: {exc}"))
                continue
            except Exception as exc:  # noqa: BLE001 源 / 网络故障 → 失败，累计连续失败
                consecutive_failures += 1
                log.warning("任务 %s 失败（连续 %d）：%s", task.name, consecutive_failures, exc)
                outcomes.append(_TaskOutcome(task.name, "failed", str(exc)))
                if self.circuit_threshold > 0 and consecutive_failures >= self.circuit_threshold:
                    circuit_open = True
                    log.error("连续失败达 %d，熔断跳闸，推迟剩余 %d 个任务",
                              consecutive_failures, len(tasks) - idx - 1)
                continue

            # --- 旁路验证码判据（任务返回但内容为验证码页）---
            if self.captcha_check is not None:
                try:
                    is_captcha = bool(self.captcha_check(result))
                except Exception:  # noqa: BLE001 判据自身异常不应影响主流程
                    is_captcha = False
                if is_captcha:
                    log.info("任务 %s 结果判定为验证码，推迟（defer）", task.name)
                    outcomes.append(_TaskOutcome(task.name, "deferred", "captcha defer (结果判据)",
                                                 result=result))
                    continue

            # --- 成功：重置连续失败计数 ---
            consecutive_failures = 0
            outcomes.append(_TaskOutcome(task.name, "done", "ok", result=result))

            # --- 取消检查（任务执行后，及时中止）---
            if cancel_check is not None:
                try:
                    if cancel_check():
                        cancelled = True
                except Exception:  # noqa: BLE001
                    cancelled = True

        done = [o.name for o in outcomes if o.state == "done"]
        failed = [o.name for o in outcomes if o.state == "failed"]
        deferred = [o.name for o in outcomes if o.state == "deferred"]

        if cancelled:
            status = "cancelled"
        elif circuit_open:
            status = "circuit_open"
        elif failed:
            status = "partial" if done else "failed"
        elif deferred:
            status = "partial" if done else "deferred"
        else:
            status = "ok"

        ok = (not failed) and (not circuit_open) and (not cancelled)
        return {
            "ok": ok,
            "status": status,
            "n_total": len(tasks),
            "done": done,
            "failed": failed,
            "deferred": deferred,
            "consecutive_failures": consecutive_failures,
            "circuit_open": circuit_open,
            "cancelled": cancelled,
            "results": {o.name: o.result for o in outcomes if o.state == "done"},
            "details": [{"name": o.name, "state": o.state, "detail": o.detail} for o in outcomes],
            "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "note": ("连续失败熔断（阈 %d）+ cancel_check 协作中止 + captcha defer" % self.circuit_threshold),
        }
