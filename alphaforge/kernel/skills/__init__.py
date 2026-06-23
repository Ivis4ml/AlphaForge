"""SKILLS 子系统（migration.html §04）：TOOL_REGISTRY 之上的配方层。

工具是原子（单次确定性计算，登记于 ``kernel.runtime.toolkit.TOOL_REGISTRY``）；Skill 是配方
（编排多工具、产出 runs/ 产物、可单独审计、可单独绑试验预算）。本子系统把 mfa 既有的研究入口
（发现循环 / 组合搜索 / 单票 ReAct / 回测评估 / 尽调 / 新鲜度 / 舆情 / 数据接入）提炼为可打包、
可发现、可调用、自带默认口径与护栏声明的能力单元，但【不重实现】其逻辑——技能只是入口之上的
声明式包装。

核心构件：
  - ``SkillDescriptor``：SKILL.md 字段范式的不可变内存表示（caliber / guardrails / required_*
    运行时不可被调用方覆盖）。
  - ``SkillRegistry``：描述符主键索引 + ``discover(dir)`` 发现 + 静态 DAG / 权限单调性校验。
  - ``load_first_party``：注册首批一方技能（描述符 + 经护栏拦截器调用入口的 run 闭包）。
  - ``dispatch``：技能调用的唯一受治理入口（resolve → 护栏强制 → run → 审计）。

不可绕过设计（§04 三方零信任）：``touches_sealed=forbidden`` 的三方技能在 dispatch 中以
``research_only`` scope 进入，永不被签发 sealed/holdout 令牌，"单独评估封闭段"对其结构上不可达。
"""

from __future__ import annotations

from alphaforge.kernel.skills.descriptor import (
    SkillDescriptor,
    SkillValidationError,
)
from alphaforge.kernel.skills.dispatch import SkillContext, dispatch
from alphaforge.kernel.skills.loader import load_first_party
from alphaforge.kernel.skills.registry import SkillRegistry

__all__ = [
    "SkillRegistry",
    "SkillDescriptor",
    "SkillValidationError",
    "load_first_party",
    "dispatch",
    "SkillContext",
]
