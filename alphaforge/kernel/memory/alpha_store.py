"""跨 run alpha 资产库（M-6，参考 LBG-Agent 的 alpha_cards_library，做成跨运行可累积）。

与 per-run 的 AlphaCardLibrary 区别：
- 资产化：按因子 DSL 规范化哈希为 asset_id，同一因子在不同 run 被反复发现时合并为一条资产，
  保留版本/血缘历史，而非每个 run 各存一份重复卡片。
- 血缘 lineage：每条资产记录它在各 run 的出现（run_id、来源、父因子、train/val/sealed IC、门控判定）。
- 机械与人工分离：mechanical 子对象只由门控写（status / 各 IC / gate），annotation 子对象只由人写
  （notes / tags / human_verdict）。两者物理隔离，人工标注【永远不能】改写或翻转机械判定，
  避免"人觉得这个好"悄悄把未过门控的因子放进生产（顾问 M-6）。
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from alphaforge.config import PROJECT_ROOT

DEFAULT_STORE = PROJECT_ROOT / "alpha_store" / "assets.jsonl"


def canonical_id(dsl_spec) -> str:
    """因子 DSL 的规范化哈希（结构等价的 spec 得到同一 id，实现跨 run 去重）。"""
    s = json.dumps(dsl_spec, sort_keys=True, ensure_ascii=False, default=str)
    return "alpha_" + hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


@dataclass
class AlphaAsset:
    asset_id: str
    formula: str
    mechanism: str
    expected_sign: int
    dsl_spec: dict
    origin: str = "llm_variant"
    first_seen: str = ""
    last_seen: str = ""
    n_runs: int = 0
    best_sealed_abs_ic: float | None = None
    # 机械子对象：仅门控写入（不可被人工标注改写）
    mechanical: dict = field(default_factory=lambda: {"status": "proposed", "latest_sealed_ic": None, "latest_gate": {}})
    # 人工标注子对象：仅人写入（与机械判定物理隔离）
    annotation: dict = field(default_factory=lambda: {"notes": "", "tags": [], "human_verdict": "", "annotated_by": "", "annotated_at": ""})
    lineage: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


class AlphaStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else DEFAULT_STORE
        self.assets: dict[str, AlphaAsset] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    rec = json.loads(line)
                    self.assets[rec["asset_id"]] = AlphaAsset(**rec)

    def ingest_card(self, card, run_id: str, parents: list[str] | None = None) -> str:
        """把一张 AlphaCard 合并入资产库，追加一条 run 血缘。仅写机械字段。"""
        aid = canonical_id(card.dsl_spec)
        now = _dt.datetime.now().isoformat(timespec="seconds")
        asset = self.assets.get(aid)
        if asset is None:
            asset = AlphaAsset(
                asset_id=aid, formula=card.formula, mechanism=card.mechanism,
                expected_sign=int(card.expected_sign), dsl_spec=card.dsl_spec,
                origin=card.origin, first_seen=now,
            )
            self.assets[aid] = asset
        asset.last_seen = now
        asset.n_runs += 1
        asset.lineage.append({
            "run_id": run_id, "created": now, "card_id": card.card_id,
            "parents": parents or ([card.base] if card.base else []),
            "train_ic": card.train_ic, "val_ic": card.val_ic, "sealed_ic": card.sealed_ic,
            "status": card.status, "gate": card.gate, "origin": card.origin,
        })
        # 机械子对象：取本次门控结果（status / sealed_ic / gate）；best 取历次封闭 |IC| 最大
        asset.mechanical = {"status": card.status, "latest_sealed_ic": card.sealed_ic, "latest_gate": card.gate}
        if card.sealed_ic is not None:
            cur = asset.best_sealed_abs_ic
            asset.best_sealed_abs_ic = abs(card.sealed_ic) if cur is None else max(cur, abs(card.sealed_ic))
        return aid

    def ingest_library(self, lib, run_id: str) -> list[str]:
        """把一个 per-run AlphaCardLibrary 的已接受卡片全部并入。"""
        return [self.ingest_card(c, run_id) for c in lib.accepted()]

    def annotate(self, asset_id: str, *, notes: str | None = None, tags: list[str] | None = None,
                 human_verdict: str | None = None, by: str = "") -> bool:
        """写人工标注。【只】改 annotation 子对象，绝不触碰 mechanical / status。"""
        asset = self.assets.get(asset_id)
        if asset is None:
            return False
        a = asset.annotation
        if notes is not None:
            a["notes"] = notes
        if tags is not None:
            a["tags"] = list(tags)
        if human_verdict is not None:
            a["human_verdict"] = human_verdict   # 仅记录人的看法，不进入任何机械门控
        a["annotated_by"] = by
        a["annotated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
        return True

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            for a in self.assets.values():
                f.write(json.dumps(a.as_dict(), ensure_ascii=False, default=float) + "\n")

    def summary(self) -> dict:
        from collections import Counter

        sealed_validated = [a for a in self.assets.values() if a.mechanical.get("status") == "sealed_validated"]
        annotated = [a for a in self.assets.values() if a.annotation.get("annotated_at")]
        return {
            "n_assets": len(self.assets),
            "n_sealed_validated": len(sealed_validated),
            "n_multi_run": sum(1 for a in self.assets.values() if a.n_runs > 1),
            "n_annotated": len(annotated),
            "by_status": dict(Counter(a.mechanical.get("status") for a in self.assets.values())),
            "store_path": str(self.path),
        }

    def to_records(self) -> list[dict]:
        return [a.as_dict() for a in self.assets.values()]

    def top_by_sealed(self, k: int = 10) -> list[dict]:
        ranked = sorted([a for a in self.assets.values() if a.best_sealed_abs_ic is not None],
                        key=lambda a: a.best_sealed_abs_ic, reverse=True)
        return [{"asset_id": a.asset_id, "formula": a.formula, "best_sealed_abs_ic": a.best_sealed_abs_ic,
                 "n_runs": a.n_runs, "status": a.mechanical.get("status"),
                 "human_verdict": a.annotation.get("human_verdict", "")} for a in ranked[:k]]
