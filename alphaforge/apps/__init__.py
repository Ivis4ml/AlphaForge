"""apps 层（最上层编排）：把 core / market / providers / kernel 各层装配成一次可复现的全链路运行。

铁律方向：apps 可 import 任意下层（core / market / providers / kernel / config）；下层不得反向 import apps。
本层不实现任何统计 / 市场 / 数据原语，只做阶段编排、容错（``_safe``）、事件上报与产物写出。

入口：``run_pipeline``（见 ``alphaforge.apps.pipeline``）。
"""

from __future__ import annotations

from alphaforge.apps.pipeline import run_pipeline

__all__ = ["run_pipeline"]
