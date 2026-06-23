"""kernel/subagents —— 多专长子代理（并行提议 / 对抗 critic / 交叉评审 / swarm）。

本子包实现内核层的"子代理（多专长并行）"与"红队仅附加不翻转"诚实性机制：

- :mod:`proposer`：因子提议器（多视角确定性变体模板 + LLM 优先、离线回退）。
- :mod:`critic`：对抗式 critic（11 项机械检验为准；LLM 红队仅附加意见，不翻转机械判定）。
- :mod:`advisor`：六 advisor 交叉评审（只复核已生成证据，不翻转机械门控）。
- :mod:`swarm`：并行 swarm（多视角工人 → train/val 自检 → 协调者合并；工人永不触碰 sealed）。

依赖约束（与 kernel/ 一致）：可 import ``alphaforge.core.*``、``alphaforge.config``、
``alphaforge.kernel.*``、标准库、numpy、pandas；不得 import apps / providers / market。
"""

from __future__ import annotations

from alphaforge.kernel.subagents.advisor import build_advisor_review
from alphaforge.kernel.subagents.critic import critique_factor
from alphaforge.kernel.subagents.proposer import propose

__all__ = ["propose", "critique_factor", "build_advisor_review"]
