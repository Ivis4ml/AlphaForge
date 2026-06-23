"""市场无关冻结常量（迁移自 A 股 ``mfa/constants.py``）。

市场专有的买卖时点 / session 划分 / 限价比例迁入各 MarketSpec（见 ``market/``）；
本模块仅保留与市场无关的评估口径常量：top 分位、IC 指标集、回测区间。
"""

from __future__ import annotations

# top 分位切点（组合构建的多档；migration.html 沿用）。
TOP_QUANTILES: tuple[float, ...] = (0.10, 0.05, 0.01)

# IC 指标集（排除多空收益）。RankIC 为主，ICIR / t-stat 为统计稳健性。
METRIC_SET: tuple[str, ...] = (
    "rank_ic", "pearson_ic", "icir", "ic_positive_ratio", "abs_ic_mean", "ic_tstat",
)

# 因子时域类别（migration.html §08：可扩展期权衰减 / 对冲类）。
HORIZON_CLASSES: tuple[str, ...] = (
    "A_overnight_survivable",   # 隔夜可存活（横截面 alpha）
    "B_entry_timing",           # 入场择时（日内）
    "C_option_decay",           # 期权时间衰减（期权层）
    "D_hedging",                # 对冲类（期权层）
)

# 可复现固定随机种子默认值（各 run 的 manifest 记录实际值）。
DEFAULT_SEED: int = 20260618
