"""能力令牌门控（P0 不变量 1：holdout 物理隔离的强制升格）。

``physical_split`` 返回独立副本，但没有任何机制阻止后续调用方拿到 holdout 后直接评估。
本模块把 "谁能评估 holdout / sealed" 升格为带签名能力令牌的强制门：

- 评估 holdout / sealed 的函数要求传入一枚作用域匹配、面板指纹匹配、签名有效的
  ``CapabilityToken``；缺令牌或任一项不符即 ``CapabilityDenied``。
- 令牌由 ``KernelGate`` 用进程内密钥签名；第三方无法伪造令牌（不知道密钥则签名对不上），
  也无法把 research_only 令牌当作 holdout_eval 用（作用域写进签名）。
- 密钥来源：环境变量 ``ALPHAFORGE_KERNEL_SECRET``；未设置时用每进程随机 nonce（仅本进程
  内签发的令牌有效，进程重启即失效，符合 "令牌为运行内授权" 语义）。

签名仅作授权完整性校验，非加密强保密；威胁模型是 "防止同进程内未授权代码路径误用封闭段"，
而非对抗能读取本进程内存的攻击者。
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from alphaforge.core.utils import content_hash
from alphaforge.kernel.guardrails.errors import CapabilityDenied
from alphaforge.kernel.io import emit

# 三类作用域：research 只读、holdout 评估、sealed 评估。互不可替代。
SCOPES = ("research_only", "holdout_eval", "sealed_eval")

_SECRET_ENV = "ALPHAFORGE_KERNEL_SECRET"


def _process_secret() -> str:
    """进程级签名密钥：优先环境变量，否则每进程随机 nonce（缓存于模块级）。"""
    env = os.environ.get(_SECRET_ENV)
    if env:
        return env
    global _PROCESS_NONCE
    if _PROCESS_NONCE is None:
        _PROCESS_NONCE = secrets.token_hex(32)
    return _PROCESS_NONCE


_PROCESS_NONCE: Optional[str] = None


def _sign(scope: str, panel_fingerprint: str, sealed_window: tuple[str, str], secret: str) -> str:
    """对 (scope, 面板指纹, 封闭窗) 用密钥签名。密钥参与哈希，未知密钥无法伪造。"""
    lo, hi = sealed_window
    return content_hash("capability-token", scope, panel_fingerprint, [str(lo), str(hi)], secret)


@dataclass(frozen=True)
class CapabilityToken:
    """不可变能力令牌。授权 "对某面板的某窗口做某类评估"。

    令牌内容（作用域 + 面板指纹 + 封闭窗）连同密钥决定签名。校验时用同一密钥重算签名比对，
    任一字段被篡改或作用域被冒用都会签名不符而被拒。
    """

    scope: str
    panel_fingerprint: str
    sealed_window: tuple[str, str]
    issuer: str
    issued_at: str
    signature: str

    def as_dict(self) -> dict:
        return {
            "scope": self.scope,
            "panel_fingerprint": self.panel_fingerprint,
            "sealed_window": list(self.sealed_window),
            "issuer": self.issuer,
            "issued_at": self.issued_at,
            "signature": self.signature,
        }


class KernelGate:
    """能力令牌签发与校验门。

    Args:
        secret: 显式签名密钥；None 时用进程密钥（环境变量或随机 nonce）。
        issuer: 签发者标识，写入令牌与审计。
        run_id: 可选运行标识，写入审计事件。
    """

    def __init__(self, secret: Optional[str] = None, issuer: str = "kernel", run_id: Optional[str] = None) -> None:
        self._secret = secret if secret is not None else _process_secret()
        self.issuer = issuer
        self.run_id = run_id

    def issue(
        self,
        scope: str,
        panel_fingerprint: str,
        sealed_window: tuple[str, str] = ("", ""),
    ) -> CapabilityToken:
        """签发一枚能力令牌。

        Args:
            scope: 作用域，须属 ``SCOPES``。
            panel_fingerprint: 授权面板的内容指纹。
            sealed_window: 授权窗口 (lo, hi)；research_only 可用占位空窗。

        Returns:
            已签名的 ``CapabilityToken``。

        Raises:
            CapabilityDenied: 作用域非法。
        """
        if scope not in SCOPES:
            raise CapabilityDenied(f"非法作用域：{scope!r}，须属 {SCOPES}")
        window = (str(sealed_window[0]), str(sealed_window[1]))
        token = CapabilityToken(
            scope=scope,
            panel_fingerprint=panel_fingerprint,
            sealed_window=window,
            issuer=self.issuer,
            issued_at=datetime.now(timezone.utc).isoformat(),
            signature=_sign(scope, panel_fingerprint, window, self._secret),
        )
        emit(
            "info",
            "能力令牌已签发",
            method="KernelGate.issue",
            detail=f"scope={scope} fingerprint={panel_fingerprint[:12]} window={window}",
            metrics={"scope": scope, "panel_fingerprint": panel_fingerprint},
            level="info",
        )
        return token

    def verify_signature(self, token: CapabilityToken) -> bool:
        """仅校验签名是否由本门密钥对令牌当前字段签出（不校验作用域 / 指纹匹配）。"""
        expected = _sign(token.scope, token.panel_fingerprint, token.sealed_window, self._secret)
        return secrets.compare_digest(expected, token.signature)

    def require(
        self,
        token: Optional[CapabilityToken],
        scope: str,
        panel_fingerprint: str,
    ) -> CapabilityToken:
        """要求一枚有效令牌；不符即拒绝。

        校验四项：令牌存在、作用域等于要求作用域、面板指纹匹配、签名有效（由本门密钥签出）。
        任一不符写 gate/bad 审计事件并抛 ``CapabilityDenied``。

        Args:
            token: 待校验令牌（None 表示无令牌）。
            scope: 本次操作要求的作用域。
            panel_fingerprint: 本次操作面板的内容指纹。

        Returns:
            校验通过的同一令牌（便于链式使用）。

        Raises:
            CapabilityDenied: 任一校验项不符。
        """
        reason: Optional[str] = None
        if token is None:
            reason = "缺少能力令牌"
        elif token.scope != scope:
            reason = f"作用域不符：令牌={token.scope!r} 要求={scope!r}"
        elif token.panel_fingerprint != panel_fingerprint:
            reason = f"面板指纹不符：令牌={token.panel_fingerprint[:12]} 要求={panel_fingerprint[:12]}"
        elif not self.verify_signature(token):
            reason = "签名无效（非本门密钥签出或字段被篡改）"

        if reason is not None:
            emit(
                "gate",
                "能力令牌校验失败，访问被拒绝",
                method="KernelGate.require",
                detail=reason,
                metrics={"required_scope": scope, "panel_fingerprint": panel_fingerprint},
                level="bad",
            )
            raise CapabilityDenied(reason)
        return token  # type: ignore[return-value]


__all__ = ["CapabilityToken", "KernelGate", "CapabilityDenied", "SCOPES"]
