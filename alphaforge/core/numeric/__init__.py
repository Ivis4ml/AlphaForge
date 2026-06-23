"""确定性数值工具（migration.html §08：core/numeric 下沉，供 kernel/search 引用）。

放置市场无关、可离线单测的纯数值算法：超体积 / 非支配排序辅助 / 组合工具等。
当前由 backtest 与 search 子系统填充；保持无副作用。
"""

from __future__ import annotations

import numpy as np


def hypervolume_2d(points: list[tuple[float, float]], ref: tuple[float, float]) -> float:
    """二维超体积（最大化目标，参考点为劣界）。用于多目标 Pareto 前沿质量度量。

    points / ref 均为「越大越好」的目标坐标。返回前沿相对 ref 支配的面积。
    """
    pts = [(x, y) for x, y in points if x >= ref[0] and y >= ref[1]]
    if not pts:
        return 0.0
    # 按 x 降序，逐点累加矩形条带面积（标准 2D HV 扫描）。
    pts.sort(key=lambda p: p[0], reverse=True)
    area = 0.0
    prev_y = ref[1]
    for x, y in pts:
        if y > prev_y:
            area += (x - ref[0]) * (y - prev_y)
            prev_y = y
    return float(area)


def dominates(a: dict, b: dict, keys: tuple[str, ...]) -> bool:
    """a 是否支配 b（所有目标 >=，至少一个 >）。目标均为「越大越好」。"""
    ge = all((a.get(k) or -np.inf) >= (b.get(k) or -np.inf) for k in keys)
    gt = any((a.get(k) or -np.inf) > (b.get(k) or -np.inf) for k in keys)
    return ge and gt
