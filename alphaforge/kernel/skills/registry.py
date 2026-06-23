"""SkillRegistry —— SKILL.md 描述符发现与注册表（TOOL_REGISTRY 的上层配方层）。

工具是原子（单次确定性计算，登记于 ``kernel.runtime.toolkit.TOOL_REGISTRY``）；Skill 是配方
（编排多工具、产出 runs/ 产物、可单独审计、可单独绑试验预算）。本注册表是技能的主键索引，
并在注册 / 发现时强制两条静态不变量（§04）：

1. ``calls_skills`` 构成的有向图必须无环（可静态校验的 Skill DAG）。
2. 调用链上权限单调不增：下游技能的封闭段访问权与试验预算不得高于上游
   （sealed access + trial budget cannot increase along the call chain）。

注册表只持有描述符与可选的 ``run`` 可调用（由 loader 绑定）；它不执行技能，执行经
``dispatch``（唯一受治理入口）。``discover(dir)`` 扫描目录加载 SKILL.md / .yaml 文件。
"""

from __future__ import annotations

import os
from typing import Callable, Optional

from alphaforge.kernel.io import emit
from alphaforge.kernel.runtime.toolkit import TOOL_REGISTRY
from alphaforge.kernel.skills.descriptor import SkillDescriptor, SkillValidationError

# 封闭段触碰级别的偏序（数值越大权限越高）。用于调用链单调性校验。
_SEALED_RANK = {"never": 0, "forbidden": 0, "controlled": 2}

# 已知原子工具名（TOOL_REGISTRY 主键），技能为其上层配方。
_KNOWN_TOOLS = {t["name"] for t in TOOL_REGISTRY}


class SkillRegistry:
    """技能描述符注册表 + 可选 run 绑定 + 静态 DAG / 单调性校验。

    Attributes:
        atomic_tools: 底层原子工具名集合（TOOL_REGISTRY 主键），仅供参考 / 审计。
    """

    def __init__(self) -> None:
        self._skills: dict[str, SkillDescriptor] = {}
        self._runs: dict[str, Callable] = {}
        self.atomic_tools = set(_KNOWN_TOOLS)

    # ---------- 注册 / 查询 ----------

    def register(self, descriptor: SkillDescriptor, run: Optional[Callable] = None,
                 overwrite: bool = False) -> SkillDescriptor:
        """注册一个技能描述符（可选绑定 run 可调用）。

        Args:
            descriptor: 已校验的 ``SkillDescriptor``。
            run: 可选执行闭包 ``run(inputs: dict, ctx) -> dict``；由 loader 绑定，
                 内部经护栏拦截器调用被包装的入口。
            overwrite: 同名是否覆盖（默认拒绝重名，防止静默漂移）。

        Returns:
            注册的描述符。

        Raises:
            SkillValidationError: 重名且未允许覆盖。
        """
        name = descriptor.name
        if name in self._skills and not overwrite:
            raise SkillValidationError(f"技能重名：{name!r} 已注册（overwrite=False）。")
        self._skills[name] = descriptor
        if run is not None:
            self._runs[name] = run
        emit("info", "技能已注册", method="SkillRegistry.register",
             detail=f"{name} v{descriptor.version} owner={descriptor.owner} "
                    f"touches_sealed={descriptor.touches_sealed} counts_dsr={descriptor.counts_dsr}",
             metrics={"skill": name, "counts_dsr": descriptor.counts_dsr}, level="info")
        return descriptor

    def get(self, name: str) -> SkillDescriptor:
        """按名取描述符。

        Raises:
            KeyError: 未注册。
        """
        if name not in self._skills:
            raise KeyError(f"未注册的技能：{name!r}（已注册：{sorted(self._skills)}）")
        return self._skills[name]

    def get_run(self, name: str) -> Optional[Callable]:
        """取技能的 run 可调用（未绑定时返回 None）。"""
        return self._runs.get(name)

    def has(self, name: str) -> bool:
        return name in self._skills

    def list(self) -> list[str]:
        """返回已注册技能名（排序）。"""
        return sorted(self._skills)

    def descriptors(self) -> list[SkillDescriptor]:
        return [self._skills[n] for n in self.list()]

    # ---------- 发现 ----------

    def discover(self, directory: str) -> list[str]:
        """扫描目录加载 SKILL.md / *.yaml / *.yml 描述符文件并注册。

        Args:
            directory: 含描述符文件的根目录（递归扫描）。

        Returns:
            新注册的技能名列表。

        Raises:
            SkillValidationError: 某描述符文件解析或校验失败（携带文件路径）。
        """
        loaded: list[str] = []
        if not os.path.isdir(directory):
            emit("warn", "技能发现目录不存在", method="SkillRegistry.discover",
                 detail=directory, level="warn")
            return loaded
        for root, _dirs, files in os.walk(directory):
            for fn in sorted(files):
                if fn == "SKILL.md" or fn.endswith((".yaml", ".yml")):
                    path = os.path.join(root, fn)
                    try:
                        with open(path, "r", encoding="utf-8") as fh:
                            text = fh.read()
                        desc = SkillDescriptor.from_yaml(text)
                    except SkillValidationError as exc:
                        raise SkillValidationError(f"{path}: {exc}") from exc
                    self.register(desc, overwrite=True)
                    loaded.append(desc.name)
        emit("info", "技能发现完成", method="SkillRegistry.discover",
             detail=f"{directory}: 加载 {len(loaded)} 个技能 {loaded}", level="info")
        return loaded

    # ---------- 静态校验 ----------

    def validate_dag(self) -> bool:
        """校验 calls_skills 构成的有向图无环，且调用链上权限单调不增。

        两条不变量（§04）：
          (a) 无环：``calls_skills`` 形成可静态校验的 DAG，禁止技能调用环。
          (b) 单调不增：对每条边 ``A → B``，B 的封闭段访问权与试验预算不得高于 A。

        Returns:
            True（校验通过）。

        Raises:
            SkillValidationError: 存在未声明的被调技能、调用环、或权限沿边上升。
        """
        # 1) 被调技能须已注册（否则 DAG 不完整）。
        for name, desc in self._skills.items():
            for callee in desc.calls_skills:
                if callee not in self._skills:
                    raise SkillValidationError(
                        f"技能 {name!r} 的 calls_skills 引用未注册技能 {callee!r}。")

        # 2) 无环检测（DFS 三色）。
        WHITE, GRAY, BLACK = 0, 1, 2
        color = {n: WHITE for n in self._skills}
        stack: list[str] = []

        def visit(node: str) -> None:
            color[node] = GRAY
            stack.append(node)
            for callee in self._skills[node].calls_skills:
                if color[callee] == GRAY:
                    cycle = stack[stack.index(callee):] + [callee]
                    raise SkillValidationError(
                        f"calls_skills 存在环：{' -> '.join(cycle)}（Skill DAG 必须无环）。")
                if color[callee] == WHITE:
                    visit(callee)
            stack.pop()
            color[node] = BLACK

        for n in self._skills:
            if color[n] == WHITE:
                visit(n)

        # 3) 调用链单调不增：逐边校验 B 权限 ≤ A 权限。
        for name, desc in self._skills.items():
            up_seal = _SEALED_RANK.get(desc.touches_sealed, 0)
            up_budget = desc.planned_trials
            for callee in desc.calls_skills:
                cd = self._skills[callee]
                down_seal = _SEALED_RANK.get(cd.touches_sealed, 0)
                down_budget = cd.planned_trials
                if down_seal > up_seal:
                    raise SkillValidationError(
                        f"权限沿调用边上升：{name}(touches_sealed={desc.touches_sealed}) -> "
                        f"{callee}(touches_sealed={cd.touches_sealed})；封闭段访问权须单调不增。")
                if down_budget > up_budget:
                    raise SkillValidationError(
                        f"试验预算沿调用边上升：{name}(planned={up_budget}) -> "
                        f"{callee}(planned={down_budget})；试验预算须单调不增。")

        emit("info", "Skill DAG 校验通过", method="SkillRegistry.validate_dag",
             detail=f"{len(self._skills)} 个技能，无环且权限单调不增", level="good")
        return True

    def topo_order(self) -> list[str]:
        """返回 calls_skills DAG 的拓扑序（被调者在前）。前提：已通过 validate_dag。"""
        order: list[str] = []
        seen: set[str] = set()

        def visit(node: str) -> None:
            if node in seen:
                return
            seen.add(node)
            for callee in self._skills[node].calls_skills:
                visit(callee)
            order.append(node)

        for n in sorted(self._skills):
            visit(n)
        return order


__all__ = ["SkillRegistry"]
