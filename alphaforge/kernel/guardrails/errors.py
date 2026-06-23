"""护栏强制执行异常。

三类异常对应三类不可绕过的拒绝：
- ``SealedViolation``：对同一 sealed-once 键的重复消费（一次性原则被破坏）。
- ``CapabilityDenied``：能力令牌缺失 / 作用域不符 / 签名不符（越权访问 holdout / sealed）。
- ``GuardrailDenied``：拦截器链上的其它拒绝（PIT 泄漏、门控不通过等通用护栏拒绝）。
"""

from __future__ import annotations


class GuardrailError(Exception):
    """所有护栏异常的基类，便于上层统一捕获护栏拒绝。"""


class SealedViolation(GuardrailError):
    """违反 sealed-once 一次性消费原则：同一封闭键被二次评估。"""


class CapabilityDenied(GuardrailError):
    """能力令牌校验失败：缺令牌、作用域不符、面板指纹不符或签名无效。"""


class GuardrailDenied(GuardrailError):
    """拦截器链通用拒绝（PIT 泄漏检查未过、门控未通过等）。"""


__all__ = ["GuardrailError", "SealedViolation", "CapabilityDenied", "GuardrailDenied"]
