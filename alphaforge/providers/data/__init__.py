"""数据装配子层：中央面板组装 ``build_panel`` 与美股数据清洗质量报告 ``quality_report``。

``build_panel`` 是 providers 与下游（factors / backtest / governance）的边界：吸收市场差异，
产出满足 ``core.schema.STABLE_CONTRACT`` 的统一面板。
"""

from alphaforge.providers.data.panel import build_panel
from alphaforge.providers.data.quality import quality_report

__all__ = ["build_panel", "quality_report"]
