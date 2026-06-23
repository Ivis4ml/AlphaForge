"""样本外协议的护栏命名空间转出口 + 面板指纹。

本模块把 ``alphaforge.core.governance.protocol`` 的纯函数（physical_split / TrialCounter /
walk_forward_ic / plan_budget）原样转出，使调用方经护栏命名空间使用它们，从而所有受治理的
评估都从 guardrails 进入；护栏不重新实现这些纯函数，只在其外围强制不变量。

新增 ``panel_fingerprint``：对一个面板（DataFrame）取稳定内容指纹，作为 sealed-once 账本键
与能力令牌的面板身份字段。指纹覆盖 (排序后标的集合, 交易日区间, 行数, 列集合)，对同一
面板内容稳定、对内容变化敏感，不读取逐行数值（避免昂贵且对排序敏感的全量哈希）。
"""

from __future__ import annotations

import pandas as pd

from alphaforge.core.governance.protocol import (
    Fold,
    TrialCounter,
    physical_split,
    plan_budget,
    purged_walk_forward,
    walk_forward_ic,
)
from alphaforge.core.utils import content_hash

__all__ = [
    "Fold",
    "TrialCounter",
    "physical_split",
    "plan_budget",
    "purged_walk_forward",
    "walk_forward_ic",
    "panel_fingerprint",
]


def panel_fingerprint(panel: pd.DataFrame) -> str:
    """对面板取稳定内容指纹（sealed 账本键 / 能力令牌的面板身份）。

    指纹 = content_hash 覆盖：
      - 排序后的标的集合（symbol 唯一值，排序去抖）；
      - 交易日区间 (min trade_date, max trade_date)；
      - 行数 n_rows；
      - 排序后的列集合。

    同一面板内容得同一指纹；标的、区间、行数或列集合任一变化即变指纹。空面板返回对
    "空" 的稳定哈希。要求面板至少含 ``symbol`` 与 ``trade_date`` 列；缺列时退化为仅按
    可得字段计算（不抛异常，便于对非标准面板也能产生稳定键）。

    Args:
        panel: 行情面板 DataFrame，期望含 ``symbol`` / ``trade_date`` 列。

    Returns:
        十六进制 sha1 指纹字符串。
    """
    if panel is None or len(panel) == 0:
        return content_hash("panel_fingerprint", "empty")

    symbols: list[str] = []
    if "symbol" in panel.columns:
        symbols = sorted(str(s) for s in pd.unique(panel["symbol"]))

    date_lo: str | None = None
    date_hi: str | None = None
    if "trade_date" in panel.columns and len(panel) > 0:
        col = panel["trade_date"]
        date_lo = str(col.min())
        date_hi = str(col.max())

    n_rows = int(len(panel))
    columns = sorted(str(c) for c in panel.columns)

    return content_hash(
        "panel_fingerprint",
        symbols,
        [date_lo, date_hi],
        n_rows,
        columns,
    )
