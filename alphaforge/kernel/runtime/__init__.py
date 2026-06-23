"""运行时研究内核（B-1）：统一工具层、组合合成、运行产物读写。

- :mod:`toolkit`：唯一研究内核 + 共享动作空间（TOOL_REGISTRY / caliber 统一口径快照），
  各入口（单票 ReAct / 流水线 / GRPO 组合搜索 / 密封发现 / 舆情上下文）共用同一套薄封装。
- :mod:`combine`：等权合成、IC 衰减、残差增量；前向收益与 RankIC 口径复用封闭协议。
- :mod:`artifacts`：runs/<run_id>/ 产物契约（每个产物一个 JSON 文件，index.json 持有
  summary 摘要 + artifacts 清单），供 GUI 消费。
"""

from __future__ import annotations
