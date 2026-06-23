"""期权并行子系统（migration.html §09.2，roadmap P0-4 最后且范围最小）。

首轮仅预留接口与契约占位，不改核心。依赖 core + market，不依赖 kernel / providers（须经 providers 供数）。
MVP 路线：chain（OptionContract + Quote + 派生 iv/delta/gamma/vega/theta/moneyness/dte，强制 PIT）→
pricing（供应商 IV/Greeks 优先 + BS 闭式 + Brent/Newton 反解兜底，Wolfram 第二轨核对）→
factors（IV skew / term structure / put-call ratio / GEX / IV-RV spread）→
signal_map（标的 score → 期权结构）→ backtest（复用 core 口径 + 期权摩擦）。
"""

from alphaforge.options.chain import OptionContract, OptionQuote

__all__ = ["OptionContract", "OptionQuote"]
