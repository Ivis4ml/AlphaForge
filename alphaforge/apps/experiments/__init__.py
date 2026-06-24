"""受控实验子系统（apps 层编排：core + market + providers + kernel）。

从 minute_factor_agent 的 ``mfa.experiments`` 忠实移植并适配为 AlphaForge 包结构与美股 T+0
结算口径。四个受控实验 + 一个消融框架，每个 ``run_*`` 返回一个 JSON 可序列化的产物 dict；
数据不足时返回带说明的 dict 而非抛错。

- ``exp1_llm_improve.run_exp1``  大模型仅凭经济逻辑改进单因子（无数据反馈，改进后只回测一次）。
- ``exp2_dynamic_exit.run_exp2`` 动态退出（止盈/止损/时间止）对比固定时点卖出。
- ``exp3_multifactor.run_exp3``  多因子残差增量与留一法边际贡献。
- ``exp4_sentiment.run_exp4``    舆情情绪因子（美股多源新闻 Reuters/Bloomberg/WSJ + Fear&Greed）。
- ``ablation.run_ablation``      逐组件消融，量化各组件对 IC 与组合收益的贡献。

铁律方向：apps 可 import 任意下层；下层不得反向 import apps。结算锚点经
``MarketSpec.calendar.settlement_anchor`` 注入（美股 T+0 = 当日卖出映射 + 收盘卖点分钟）。
"""

from __future__ import annotations

from alphaforge.apps.experiments import (
    ablation,
    exp1_llm_improve,
    exp2_dynamic_exit,
    exp3_multifactor,
    exp4_sentiment,
)
from alphaforge.apps.experiments.ablation import run_ablation
from alphaforge.apps.experiments.exp1_llm_improve import run_exp1
from alphaforge.apps.experiments.exp2_dynamic_exit import run_exp2
from alphaforge.apps.experiments.exp3_multifactor import run_exp3
from alphaforge.apps.experiments.exp4_sentiment import run_exp4

__all__ = [
    "exp1_llm_improve",
    "exp2_dynamic_exit",
    "exp3_multifactor",
    "exp4_sentiment",
    "ablation",
    "run_exp1",
    "run_exp2",
    "run_exp3",
    "run_exp4",
    "run_ablation",
]
