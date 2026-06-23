"""SKILL.md 描述符（migration.html §04 字段范式）。

``SkillDescriptor`` 是一个声明式数据类，逐字段对应 SKILL.md 范式：
``name / version / kind / owner / description / triggers / inputs / outputs /
caliber / guardrails{data_segments, touches_sealed, trial_budget, pit_required,
no_lookahead, data_gap_policy} / required_data / required_mcp / calls_skills``。

声明语义（§04 钉注）：``caliber`` / ``guardrails`` / ``required_*`` 在运行时不可被调用方
覆盖。描述符为不可变值对象（``frozen``），dispatch 只读取它来强制护栏，不接受外部传入的
护栏覆盖参数；调用方能改的只有 ``inputs`` 暴露的、与口径无关的研究参数。

信任层级（§04 默认权限基线）：``owner=third-party`` 的技能为零信任沙箱，解析时强制
``touches_sealed=forbidden``（结构上不可达封闭段）、数据段收敛为 ``research``、不得声明
正的试验预算（硬性上限），且不得进程内 import core 纯函数（只能经 dispatch 受治理接口）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

# 合法取值集合（§04）。
SKILL_KINDS = ("workflow", "tool-bundle")
SKILL_OWNERS = ("first-party", "third-party")
TOUCHES_SEALED = ("never", "controlled", "forbidden")
DATA_GAP_POLICIES = ("annotate", "block", "ignore")

# 护栏作用域映射：touches_sealed → dispatch 进入护栏拦截器时使用的 scope。
# never / forbidden 的技能以 research_only 进入（不持封闭段令牌，结构上不触碰封闭段）。
# controlled 走 holdout_eval：dispatch 边界做能力门校验（调用方须持有效 sealed/holdout 令牌
# 方可调度受控技能），但【不在边界消费 sealed-once 账本】——封闭段一次性消费属被包装入口内部的
# sealed_eval_once（键 = holdout 面板指纹 + 封闭窗 + 卡片集合哈希），不在 dispatch 这一层用占位
# 指纹误占账本键。
_SEALED_SCOPE = {
    "never": "research_only",
    "forbidden": "research_only",
    "controlled": "holdout_eval",
}


class SkillValidationError(ValueError):
    """SKILL.md 描述符字段非法或违反信任层级基线时抛出。"""


def _freeze(obj: Any) -> Any:
    """把嵌套 dict / list 冻结为不可变结构，保证描述符为只读值对象。"""
    if isinstance(obj, Mapping):
        return _FrozenDict({k: _freeze(v) for k, v in obj.items()})
    if isinstance(obj, (list, tuple)):
        return tuple(_freeze(v) for v in obj)
    return obj


class _FrozenDict(Mapping):
    """只读 Mapping：描述符中 guardrails / caliber / triggers 等子结构用它承载。

    支持 ``.get`` / ``[]`` / 迭代，但不支持赋值，使 ``caliber`` / ``guardrails`` 运行时
    不可被改写（§04：声明式，运行时不可覆盖）。
    """

    __slots__ = ("_d",)

    def __init__(self, d: Mapping[str, Any]) -> None:
        object.__setattr__(self, "_d", dict(d))

    def __getitem__(self, key: str) -> Any:
        return self._d[key]

    def __iter__(self):
        return iter(self._d)

    def __len__(self) -> int:
        return len(self._d)

    def __repr__(self) -> str:
        return f"FrozenDict({self._d!r})"

    def as_dict(self) -> dict:
        """返回普通 dict 浅快照（递归解冻），便于审计 / 序列化。"""
        out: dict = {}
        for k, v in self._d.items():
            if isinstance(v, _FrozenDict):
                out[k] = v.as_dict()
            elif isinstance(v, tuple):
                out[k] = [vv.as_dict() if isinstance(vv, _FrozenDict) else vv for vv in v]
            else:
                out[k] = v
        return out


@dataclass(frozen=True)
class SkillDescriptor:
    """SKILL.md 字段范式的内存表示（声明式、不可变）。

    Attributes:
        name: 全局唯一标识，registry 主键。
        version: 语义版本；口径或护栏变更须升 major。
        kind: ``workflow`` | ``tool-bundle``。
        owner: ``first-party`` | ``third-party``（信任层级）。
        description: 一句话能力说明。
        triggers: {intents: [...], preconditions: [...]}，供调度发现。
        inputs: 暴露给调用方的、与口径无关的研究参数列表（每项 {name,type,default}）。
        outputs: 产出类型列表。
        caliber: 统一口径快照引用（ref / ic_method / sealed_protocol 等），运行时不可覆盖。
        guardrails: 护栏声明（见下方子键），运行时不可覆盖。
        required_data: 所需面板列契约 / 数据种类。
        required_mcp: 声明的 MCP 端点（server / endpoints / mode / pit）。
        calls_skills: 下游被调技能名列表，构成可静态校验的 Skill DAG。

    guardrails 子键：
        data_segments: 可见数据段，如 ['research']。
        touches_sealed: never | controlled | forbidden（三方默认 forbidden）。
        trial_budget: {source, planned} 或 None；仅搜索型技能预扣 TrialCounter。
        pit_required: 是否强制 PIT。
        no_lookahead: 是否强制无前视。
        data_gap_policy: annotate | block | ignore。
    """

    name: str
    version: str
    kind: str
    owner: str
    description: str
    triggers: _FrozenDict = field(default_factory=lambda: _FrozenDict({}))
    inputs: tuple = field(default_factory=tuple)
    outputs: tuple = field(default_factory=tuple)
    caliber: _FrozenDict = field(default_factory=lambda: _FrozenDict({}))
    guardrails: _FrozenDict = field(default_factory=lambda: _FrozenDict({}))
    required_data: _FrozenDict = field(default_factory=lambda: _FrozenDict({}))
    required_mcp: tuple = field(default_factory=tuple)
    calls_skills: tuple = field(default_factory=tuple)

    # ---------- 派生只读视图 ----------

    @property
    def counts_dsr(self) -> bool:
        """是否计入全局 TrialCounter（DSR 分母）。

        判据（§04）：仅【搜索型】技能（声明了正 ``trial_budget``）计入；评估型 / 接入型 /
        探针型不消耗试验预算。以 ``guardrails.trial_budget.planned > 0`` 为机械判据。
        """
        tb = self.guardrails.get("trial_budget")
        if not isinstance(tb, Mapping):
            return False
        try:
            return int(tb.get("planned", 0)) > 0
        except (TypeError, ValueError):
            return False

    @property
    def planned_trials(self) -> int:
        """声明的试验预算 planned（不计入时为 0）。"""
        tb = self.guardrails.get("trial_budget")
        if not isinstance(tb, Mapping):
            return 0
        try:
            return max(0, int(tb.get("planned", 0)))
        except (TypeError, ValueError):
            return 0

    @property
    def touches_sealed(self) -> str:
        """封闭段触碰级别（never | controlled | forbidden）。"""
        return str(self.guardrails.get("touches_sealed", "never"))

    @property
    def sealed_scope(self) -> str:
        """dispatch 进入护栏拦截器时使用的 scope（controlled→sealed_eval，否则 research_only）。"""
        return _SEALED_SCOPE.get(self.touches_sealed, "research_only")

    @property
    def data_segments(self) -> tuple:
        seg = self.guardrails.get("data_segments")
        if isinstance(seg, (list, tuple)):
            return tuple(seg)
        return ("research",)

    def as_dict(self) -> dict:
        """完整 dict 快照（审计 / 序列化）。"""
        return {
            "name": self.name,
            "version": self.version,
            "kind": self.kind,
            "owner": self.owner,
            "description": self.description,
            "triggers": self.triggers.as_dict(),
            "inputs": [dict(i) if isinstance(i, _FrozenDict) else i for i in self.inputs],
            "outputs": list(self.outputs),
            "caliber": self.caliber.as_dict(),
            "guardrails": self.guardrails.as_dict(),
            "required_data": self.required_data.as_dict(),
            "required_mcp": [dict(m) if isinstance(m, _FrozenDict) else m for m in self.required_mcp],
            "calls_skills": list(self.calls_skills),
            "counts_dsr": self.counts_dsr,
        }

    # ---------- 解析 ----------

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SkillDescriptor":
        """从 dict 构造并校验描述符（含信任层级基线强制）。

        Args:
            data: SKILL.md 字段 dict。

        Returns:
            校验通过的不可变 ``SkillDescriptor``。

        Raises:
            SkillValidationError: 必填字段缺失、枚举值非法、或违反三方信任基线。
        """
        if not isinstance(data, Mapping):
            raise SkillValidationError(f"SKILL 描述符须为映射，得到 {type(data).__name__}")

        for required in ("name", "version", "kind", "owner", "description"):
            if not data.get(required):
                raise SkillValidationError(f"SKILL 描述符缺少必填字段：{required!r}")

        name = str(data["name"])
        kind = str(data["kind"])
        owner = str(data["owner"])
        if kind not in SKILL_KINDS:
            raise SkillValidationError(f"{name}: 非法 kind={kind!r}，须属 {SKILL_KINDS}")
        if owner not in SKILL_OWNERS:
            raise SkillValidationError(f"{name}: 非法 owner={owner!r}，须属 {SKILL_OWNERS}")

        guardrails = dict(data.get("guardrails") or {})
        guardrails = _normalize_guardrails(name, owner, guardrails)

        triggers = dict(data.get("triggers") or {})
        required_data = dict(data.get("required_data") or {})

        inputs = _freeze(list(data.get("inputs") or []))
        outputs = tuple(data.get("outputs") or [])
        required_mcp = _freeze(list(data.get("required_mcp") or []))
        calls_skills = tuple(str(s) for s in (data.get("calls_skills") or []))

        if owner == "third-party" and required_mcp:
            # 三方默认仅 allowlist 只读工具：此处不放行非只读声明（保守拒绝写模式）。
            for m in required_mcp:
                mode = m.get("mode") if isinstance(m, Mapping) else None
                if mode not in (None, "read-only"):
                    raise SkillValidationError(
                        f"{name}: 三方技能 MCP 仅允许 read-only，得到 mode={mode!r}")

        return cls(
            name=name,
            version=str(data["version"]),
            kind=kind,
            owner=owner,
            description=str(data["description"]),
            triggers=_FrozenDict(triggers),
            inputs=tuple(inputs),
            outputs=outputs,
            caliber=_FrozenDict(dict(data.get("caliber") or {})),
            guardrails=_FrozenDict(guardrails),
            required_data=_FrozenDict(required_data),
            required_mcp=tuple(required_mcp),
            calls_skills=calls_skills,
        )

    @classmethod
    def from_yaml(cls, text: str) -> "SkillDescriptor":
        """从 SKILL.md / .yaml 文本解析描述符。

        支持两种载体：纯 YAML，或带 ``---`` front-matter 的 Markdown（取首个 front-matter 块）。

        Args:
            text: YAML 或带 front-matter 的 Markdown 文本。

        Returns:
            校验通过的 ``SkillDescriptor``。

        Raises:
            SkillValidationError: 文本无法解析为映射或字段非法。
        """
        import yaml

        body = _extract_front_matter(text)
        try:
            data = yaml.safe_load(body)
        except yaml.YAMLError as exc:  # pragma: no cover - 解析错误路径
            raise SkillValidationError(f"SKILL YAML 解析失败：{exc}") from exc
        if not isinstance(data, Mapping):
            raise SkillValidationError("SKILL 文本未解析出字段映射。")
        return cls.from_dict(data)


def _normalize_guardrails(name: str, owner: str, g: dict) -> dict:
    """规范化护栏字段并强制信任层级基线。

    一方默认：touches_sealed ∈ {never, controlled}；可声明正 trial_budget。
    三方默认（§04 零信任沙箱）：touches_sealed=forbidden（结构上不可达）、数据段收敛为
    research、trial_budget 仅作硬性上限（不得为发现型预扣，planned 归零或视为上限）。
    """
    g = dict(g)
    # 默认值。
    g.setdefault("data_segments", ["research"])
    g.setdefault("touches_sealed", "forbidden" if owner == "third-party" else "never")
    g.setdefault("pit_required", True)
    g.setdefault("no_lookahead", True)
    g.setdefault("data_gap_policy", "annotate")
    g.setdefault("trial_budget", None)

    ts = str(g["touches_sealed"])
    if ts not in TOUCHES_SEALED:
        raise SkillValidationError(f"{name}: 非法 touches_sealed={ts!r}，须属 {TOUCHES_SEALED}")

    dgp = str(g["data_gap_policy"])
    if dgp not in DATA_GAP_POLICIES:
        raise SkillValidationError(f"{name}: 非法 data_gap_policy={dgp!r}，须属 {DATA_GAP_POLICIES}")

    if owner == "third-party":
        # 三方信任基线：封闭段结构上不可达，数据段强制 research。
        if ts != "forbidden":
            raise SkillValidationError(
                f"{name}: 三方技能 touches_sealed 必须为 forbidden（零信任沙箱），得到 {ts!r}")
        g["data_segments"] = ["research"]
        # 三方不得声明发现型预扣预算；保留为 None（dispatch 仍按硬上限计 realized）。
        if g.get("trial_budget"):
            tb = dict(g["trial_budget"])
            tb["planned"] = 0
            tb.setdefault("source", "third-party-cap")
            g["trial_budget"] = tb

    # 校验 trial_budget 结构。
    tb = g.get("trial_budget")
    if tb is not None:
        if not isinstance(tb, Mapping):
            raise SkillValidationError(f"{name}: trial_budget 须为映射或 None，得到 {type(tb).__name__}")
        if "planned" in tb:
            try:
                int(tb["planned"])
            except (TypeError, ValueError):
                raise SkillValidationError(f"{name}: trial_budget.planned 须为整数。")
    return g


def _extract_front_matter(text: str) -> str:
    """从带 ``---`` front-matter 的 Markdown 取首个块；纯 YAML 时原样返回。"""
    stripped = text.lstrip()
    if stripped.startswith("---"):
        # 去掉首个 '---' 后，截到下一个 '---' 之前。
        rest = stripped[3:]
        end = rest.find("\n---")
        if end != -1:
            return rest[:end]
    return text


__all__ = [
    "SkillDescriptor",
    "SkillValidationError",
    "SKILL_KINDS",
    "SKILL_OWNERS",
    "TOUCHES_SEALED",
    "DATA_GAP_POLICIES",
]
