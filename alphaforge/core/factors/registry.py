"""因子注册表与元信息（技术规格 §5 因子元信息）。

每个因子带：factor_id · category · 经济机制 · 输入字段 · lookback · 方向 · 风险标签 ·
horizon_class（A 隔夜可存活 / B 仅 T 日内择时）· 来源。版本化：参数变化即新版本。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

FactorFunc = Callable[[pd.DataFrame], pd.Series]


@dataclass(frozen=True)
class FactorSpec:
    factor_id: str
    category: str
    horizon_class: str          # A_overnight_survivable | B_entry_timing
    lookback: int
    required_fields: tuple[str, ...]
    formula: str
    mechanism: str
    default_direction: int = 1  # +1 取高分位，-1 取低分位（方向归一前的先验）
    risk_tag: str = "medium_turnover"
    source: str = "技术规格 §5"
    version: str = "v1"
    origin: str = "builtin"     # builtin | llm_variant | residual

    def as_dict(self) -> dict:
        return {
            "factor_id": self.factor_id,
            "category": self.category,
            "horizon_class": self.horizon_class,
            "lookback": self.lookback,
            "required_fields": list(self.required_fields),
            "formula": self.formula,
            "mechanism": self.mechanism,
            "default_direction": self.default_direction,
            "risk_tag": self.risk_tag,
            "source": self.source,
            "version": self.version,
            "origin": self.origin,
        }


class FactorRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, FactorSpec] = {}
        self._funcs: dict[str, FactorFunc] = {}

    def register(self, spec: FactorSpec, func: FactorFunc) -> None:
        if spec.factor_id in self._specs:
            raise ValueError(f"因子重复注册: {spec.factor_id}")
        self._specs[spec.factor_id] = spec
        self._funcs[spec.factor_id] = func

    def get(self, factor_id: str) -> tuple[FactorSpec, FactorFunc]:
        return self._specs[factor_id], self._funcs[factor_id]

    def spec(self, factor_id: str) -> FactorSpec:
        return self._specs[factor_id]

    def specs(self) -> list[FactorSpec]:
        return list(self._specs.values())

    def ids(self) -> list[str]:
        return list(self._specs.keys())

    def __contains__(self, factor_id: str) -> bool:
        return factor_id in self._specs

    def metadata_frame(self) -> pd.DataFrame:
        return pd.DataFrame([s.as_dict() for s in self._specs.values()])
