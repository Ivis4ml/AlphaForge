"""Alpha cards 库（参考 LBG-Agent 的 alpha_cards_library）。

每张卡 = 一个被发现/评估过的因子，记录假设、机制、训练/验证/封闭测试 IC、门控判定与来源。
持久化为 JSONL（每行一卡），可跨运行累积、追溯、去重。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

from alphaforge.core.utils import read_json, write_json


@dataclass
class AlphaCard:
    card_id: str
    factor_id: str
    dsl_spec: dict
    formula: str
    hypothesis: str           # 可证伪的假设（编辑器提出）
    mechanism: str            # 经济机制
    expected_sign: int        # 预期 RankIC 方向 +1/-1
    origin: str = "llm_variant"   # builtin | llm_variant | offline_variant
    base: str = ""
    train_ic: float | None = None
    val_ic: float | None = None
    sealed_ic: float | None = None   # 仅在封闭测试开启后填写
    status: str = "proposed"          # proposed|accepted|rejected|sealed_validated|sealed_failed
    gate: dict = field(default_factory=dict)
    provenance: dict = field(default_factory=dict)
    created: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


class AlphaCardLibrary:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.cards: list[AlphaCard] = []
        if self.path.exists():
            for rec in read_json(self.path) if self.path.suffix == ".json" else self._read_jsonl():
                self.cards.append(AlphaCard(**rec))

    def _read_jsonl(self) -> list[dict]:
        import json

        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                out.append(json.loads(line))
        return out

    def add(self, card: AlphaCard) -> None:
        self.cards.append(card)

    def accepted(self) -> list[AlphaCard]:
        return [c for c in self.cards if c.status in ("accepted", "sealed_validated", "sealed_failed")]

    def sealed_validated(self) -> list[AlphaCard]:
        return [c for c in self.cards if c.status == "sealed_validated"]

    def save(self) -> None:
        import json

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            for c in self.cards:
                f.write(json.dumps(c.as_dict(), ensure_ascii=False, default=float) + "\n")

    def summary(self) -> dict:
        from collections import Counter

        return {"n": len(self.cards), "by_status": dict(Counter(c.status for c in self.cards)),
                "n_sealed_validated": len(self.sealed_validated())}

    def to_records(self) -> list[dict]:
        return [c.as_dict() for c in self.cards]
