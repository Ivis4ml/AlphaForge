"""交易成本模型（顾问 I-1：把评估从毛收益改为净可投资收益）。

A 股成本（默认，单位 bp）：
- 佣金 commission：双边，约万 2.5（券商不一，可配）；
- 印花税 stamp：仅卖出，2023-08 起降为千 0.5 = 5bp；
- 滑点/冲击 slippage：双边的执行成本假设；可叠加与流动性挂钩的冲击项。

36 组合是"买入 T 收盘 → 次日同点卖出"的日度完整往返，每个持仓都是一次完整往返，
故成本按"每次往返"一次性扣减：net_ret = gross_ret − roundtrip_cost。
成本是**假设**而非事实，须纳入敏感性分析，避免成本假设本身变成新的过拟合通道。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CostModel:
    commission_bps: float = 2.5   # 单边佣金
    stamp_bps: float = 5.0        # 卖出印花税（2023-08 起 5bp）
    slippage_bps: float = 5.0     # 单边滑点/冲击假设

    @property
    def roundtrip(self) -> float:
        """一次完整买入+卖出的成本（收益单位，小数）。"""
        return (2 * self.commission_bps + self.stamp_bps + 2 * self.slippage_bps) / 1e4

    @property
    def fixed_roundtrip(self) -> float:
        """与成交规模无关的往返成本（佣金×2 + 印花），容量曲线中保留不变的部分。"""
        return (2 * self.commission_bps + self.stamp_bps) / 1e4

    @property
    def flat_slippage(self) -> float:
        """flat 滑点/冲击假设的往返部分（容量曲线用规模相关冲击替换它，避免双重计成本）。"""
        return (2 * self.slippage_bps) / 1e4

    @staticmethod
    def impact_bps(participation: float, sigma_daily: float, c: float) -> float:
        """平方根冲击成本（单边，返回小数收益单位）：impact = c·σ_daily·sqrt(participation)。

        participation = 该票当次交易名义金额 / 该票日均成交额(ADV)；σ_daily 为该票日收益波动。
        c 为文献经验区间假设（约 0.3~1.0），非本数据拟合（DATA_GAP：无真实订单簿/冲击校准）。
        cost.py 顶部 docstring 早已许诺"可叠加与流动性挂钩的冲击项"，此处兑现（Round 5）。
        """
        if participation is None or participation <= 0 or sigma_daily is None or sigma_daily <= 0:
            return 0.0
        return float(c) * float(sigma_daily) * float(participation) ** 0.5

    def as_dict(self) -> dict:
        return {"commission_bps": self.commission_bps, "stamp_bps": self.stamp_bps,
                "slippage_bps": self.slippage_bps, "roundtrip_bps": round(self.roundtrip * 1e4, 2)}


DEFAULT_COST = CostModel()


def roundtrip_cost(cost: CostModel | None = None) -> float:
    return (cost or DEFAULT_COST).roundtrip
