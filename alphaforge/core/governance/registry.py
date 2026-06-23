"""因子生命周期登记与试验登记（技术规格 §11 因子治理）。

生命周期：idea → research → candidate → production → watchlist → retired。
每个因子记录元信息 + 评估摘要 + 门控判定 + 来源（builtin/llm_variant/residual），JSON 落盘可追溯。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

from alphaforge.core.utils import read_json, write_json

LIFECYCLE = ("idea", "research", "candidate", "production", "watchlist", "retired")


@dataclass
class FactorRecord:
    factor_id: str
    category: str
    origin: str
    formula: str
    mechanism: str
    lifecycle: str = "research"
    eval_summary: dict = field(default_factory=dict)
    gates: dict = field(default_factory=dict)
    version: str = "v1"


class GovernanceRegistry:
    """JSON 持久化的因子治理登记表。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.records: dict[str, dict] = {}
        if self.path.exists():
            self.records = read_json(self.path)

    def upsert(self, record: FactorRecord) -> None:
        self.records[record.factor_id] = asdict(record)

    def set_lifecycle(self, factor_id: str, stage: str) -> None:
        if stage not in LIFECYCLE:
            raise ValueError(f"未知生命周期阶段: {stage}")
        if factor_id in self.records:
            self.records[factor_id]["lifecycle"] = stage

    def admit(self, factor_id: str, gate_results: dict, eval_summary: dict) -> str:
        """按门控结果决定生命周期：通过=candidate，否则 watchlist。"""
        if factor_id not in self.records:
            return "unknown"
        self.records[factor_id]["gates"] = gate_results
        self.records[factor_id]["eval_summary"] = eval_summary
        rank_ic = (eval_summary or {}).get("rank_ic")
        passed = bool(gate_results.get("dsr_pass")) and rank_ic is not None and abs(rank_ic) >= 0.02
        stage = "candidate" if passed else "watchlist"
        self.records[factor_id]["lifecycle"] = stage
        return stage

    def save(self) -> None:
        write_json(self.path, self.records)

    def summary(self) -> dict:
        from collections import Counter

        return {"n": len(self.records), "by_lifecycle": dict(Counter(r["lifecycle"] for r in self.records.values()))}
