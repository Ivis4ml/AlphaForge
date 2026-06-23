"""报告聚合子系统（市场无关，迁移自 A 股 ``mfa/report``）。

纯产物聚合层：接收上游既有产物 dict，组装成评分卡 / 尽调报告 / 对外交付 / 候选对比，零重算、
不碰 holdout、不写文件（``build_*`` 返回 dict，由调用方写入磁盘）。本包仅依赖标准库 + numpy +
pandas + ``alphaforge.core.*``，不 import market / kernel / providers（铁律）。

工件写入器（RunWriter / ``artifacts.py``）属 kernel 运行时、另行归属，不在本包内。
"""

from __future__ import annotations

from alphaforge.core.report.candidate_comparison import build_candidate_comparison
from alphaforge.core.report.dossier_report import build_dossier
from alphaforge.core.report.factor_export import build_factor_export, factor_expressions
from alphaforge.core.report.scorecard import build_scorecard

__all__ = [
    "build_scorecard",
    "build_dossier",
    "build_factor_export",
    "factor_expressions",
    "build_candidate_comparison",
]
