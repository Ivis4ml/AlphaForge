"""A 股冻结常量（自 mfa/constants.py 移植，回归验证保留）。

来源标注：
- 买卖时点 / 36 组合：汇报执行方案 §2.1。
- session_bucket：技术规格 §2（开盘冲击 / 早盘稳定 / 上午尾段 / 午后开盘 / 午后稳定 / 尾盘重定价）。
- 涨跌停比例：市场公开规则。

时间口径：HH:MM 为北京时间；bar 时间戳 = 区间结束。RTH 为 09:30–11:30 与 13:00–15:00。
"""

from __future__ import annotations

# --- 固定买卖时点（汇报执行方案 §2.1） -------------------------------------
# 1 分钟真实口径（冻结）。切换到 1 分钟数据时启用。
FROZEN_BUY_TIMES_1MIN: tuple[str, ...] = ("09:31", "09:35", "09:40", "10:00", "14:45", "14:55")

# 15 分钟数据网格上实际存在的 bar 收盘时间（bar 时间戳 = 区间结束）。
GRID_TIMES_15MIN: tuple[str, ...] = (
    "09:45", "10:00", "10:15", "10:30", "10:45", "11:00", "11:15", "11:30",
    "13:15", "13:30", "13:45", "14:00", "14:15", "14:30", "14:45", "15:00",
)
# 15 分钟模式下的 6 点等价替代（覆盖开盘、上午、午后、尾盘），用于 6x6=36 组合。
ACTIVE_BUY_TIMES_15MIN: tuple[str, ...] = ("09:45", "10:00", "10:30", "13:15", "14:45", "15:00")

TOP_QUANTILES: tuple[float, ...] = (0.10, 0.05, 0.01)

# --- session_bucket（技术规格 §2） -----------------------------------------
# 将分钟划入六个时段；按 bar 收盘 HH:MM 归类（兼容 1 分钟与 15 分钟）。
SESSION_BUCKETS: tuple[tuple[str, str, str], ...] = (
    ("09:25", "09:45", "open_impact"),       # 开盘冲击段
    ("09:45", "10:30", "morning_stable"),    # 早盘稳定段
    ("10:30", "11:30", "morning_tail"),      # 上午尾段
    ("13:00", "13:30", "afternoon_open"),    # 午后开盘段
    ("13:30", "14:30", "afternoon_stable"),  # 午后稳定段
    ("14:30", "15:00", "closing_reprice"),   # 尾盘重定价段
)

# --- 涨跌停比例 -------------------------------------------------------------
# 比例字符串以 Decimal 解析，避免浮点误差。
DEFAULT_LIMIT_RATIOS: dict[str, str] = {
    "main_board": "0.10",
    "chinext_star": "0.20",
    "bj": "0.30",
    "st": "0.05",
}

CHINEXT_STAR_PREFIXES: tuple[str, ...] = ("300", "301", "688")
BJ_PREFIXES: tuple[str, ...] = ("43", "83", "87", "92", "920")


def board_of(symbol: str) -> str:
    """按 6 位代码前缀判定板块。"""
    s = str(symbol).zfill(6)
    if s[:3] in CHINEXT_STAR_PREFIXES:
        return "chinext_star"
    if s[:2] in ("43", "83", "87", "92") or s[:3] == "920":
        return "bj"
    return "main_board"


def session_bucket_of(hhmm: str) -> str:
    """将 HH:MM（bar 收盘时间）归入 session_bucket。"""
    for start, end, name in SESSION_BUCKETS:
        if start < hhmm <= end:
            return name
    return "morning_stable"
