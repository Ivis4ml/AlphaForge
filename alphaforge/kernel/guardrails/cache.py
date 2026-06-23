"""版本固化缓存的护栏强制包装（migration.html 不变量 III 在 sealed/holdout 评估上的强制）。

记录并强制内容寻址 + 版本固化策略：
- 回放（replay）= 离线只读：sealed / holdout 评估的复现只能读已固化条目，未命中即报缺，
  绝不发起新拉取或写入。
- 同键两个不同哈希 = 口径变更（caliber change）事件：保留原值、记事件、绝不静默覆盖。

本包装不自带磁盘实现，也不硬 import providers（kernel 不得耦合具体供应商）。底层内容寻址
缓存由调用方按需注入（任何提供 ``get`` / ``put`` 的对象，如 providers 的
``ContentAddressedCache``）。未注入时退化为纯策略声明 + 审计记账：仍会对同键异哈希发口径
变更事件，但不持有任何磁盘负载。
"""

from __future__ import annotations

from typing import Any, Optional, Protocol, runtime_checkable

from alphaforge.kernel.io import emit


@runtime_checkable
class CacheProvider(Protocol):
    """注入式内容寻址缓存协议（与 providers.ContentAddressedCache 的 get/put 兼容）。"""

    def get(self, endpoint: str, symbol: str, date: str) -> Optional[dict]:  # pragma: no cover - 协议
        ...

    def put(self, endpoint: str, symbol: str, date: str, payload: dict,
            raw_bytes: bytes, version: str) -> dict:  # pragma: no cover - 协议
        ...


class VersionPinnedCache:
    """sealed / holdout 评估的内容寻址 + 版本固化强制包装。

    Args:
        provider: 可选注入的底层内容寻址缓存（需有 get/put）。None 时仅做策略记账。
        replay: True 表示离线只读复现；写入一律被拒并发审计事件。
        run_id: 可选运行标识，写入审计事件。
    """

    def __init__(self, provider: Optional[CacheProvider] = None, replay: bool = False,
                 run_id: Optional[str] = None) -> None:
        self.provider = provider
        self.replay = bool(replay)
        self.run_id = run_id
        self.caliber_events: list[dict] = []
        # 仅在无 provider 时用于本地同键异哈希探测的轻量索引：key -> content_hash。
        self._seen: dict[tuple[str, str, str], str] = {}

    def get(self, endpoint: str, symbol: str, date: str) -> Optional[dict]:
        """读取已固化负载。无 provider 时恒为未命中（None）。"""
        if self.provider is None:
            return None
        return self.provider.get(endpoint, symbol, date)

    def put(self, endpoint: str, symbol: str, date: str, payload: dict,
            raw_bytes: bytes, version: str) -> dict:
        """写入负载（受版本固化策略约束）。

        - replay 模式：拒绝写入，发审计事件，返回 ``{stored: False, replay: True}``。
        - 同键已见不同哈希：发口径变更事件，保留原值，不覆盖，返回 ``{stored: False, caliber_change: True}``。
        - 否则委托 provider 写入（无 provider 时仅记账，返回 ``{stored: False, no_provider: True}``）。

        Returns:
            写入结果 dict。
        """
        if self.replay:
            emit(
                "gate",
                "回放模式拒绝缓存写入（离线只读复现）",
                method="VersionPinnedCache.put",
                detail=f"replay=True：{endpoint}/{symbol}/{date} 写入被拒，复现只读已固化条目。",
                metrics={"endpoint": endpoint, "symbol": symbol, "date": date},
                level="warn",
            )
            return {"stored": False, "replay": True}

        from alphaforge.core.utils import content_hash

        chash = content_hash("vpc-blob", raw_bytes.hex())
        logical = (endpoint, symbol, date)
        prior = self._seen.get(logical)
        if prior is not None and prior != chash:
            ev = {
                "endpoint": endpoint, "symbol": symbol, "date": date,
                "old_hash": prior, "new_hash": chash,
                "note": "口径变更：同键异哈希，保留原值、禁止静默覆盖（不变量 III）。",
            }
            self.caliber_events.append(ev)
            emit(
                "gate",
                "口径变更：同键异哈希，保留原值",
                method="VersionPinnedCache.put",
                detail=f"{endpoint}/{symbol}/{date} 哈希 {prior[:8]}→{chash[:8]}，保留原值标 DATA_GAP。",
                metrics=ev,
                level="warn",
            )
            return {"stored": False, "content_hash": prior, "caliber_change": True}

        if self.provider is None:
            # 无底层缓存：仅记账登记首见哈希，便于后续同键异哈希探测。
            self._seen[logical] = chash
            return {"stored": False, "no_provider": True, "content_hash": chash}

        result = self.provider.put(endpoint, symbol, date, payload, raw_bytes, version)
        # 同步底层判定到本地索引与口径事件。
        if result.get("caliber_change"):
            ev = {"endpoint": endpoint, "symbol": symbol, "date": date,
                  "content_hash": result.get("content_hash"),
                  "note": "provider 报告口径变更，保留原值。"}
            self.caliber_events.append(ev)
            emit("gate", "口径变更（来自底层缓存）", method="VersionPinnedCache.put",
                 detail=f"{endpoint}/{symbol}/{date} provider 报告口径变更。",
                 metrics=ev, level="warn")
        else:
            self._seen[logical] = chash
        return result


__all__ = ["VersionPinnedCache", "CacheProvider"]
