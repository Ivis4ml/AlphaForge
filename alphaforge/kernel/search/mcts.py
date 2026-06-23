"""GRPO × MCTS：用 PUCT 蒙特卡洛树搜索做"增量构造多因子组合"的内层搜索（AlphaZero 风味）。

为什么用 MCTS：组合是逐步构造的（加一个因子 → 选方向/系数 → 再加 → 收尾选算子），是序列决策；
好的"前缀因子链"（哪怕含弱/反向因子）可被复用、延展 —— 这正是 flat 群体采样不擅长、而 MCTS 擅长的。

与 GRPO 的结合：
- 选择 PUCT：Q + c·P·√ΣN/(1+N)，先验 P 来自 GRPO 反思器的 guidance（偏好/规避家族、强对、单因子 |IC|）。
- 价值 value：混合三者（用户要求"都要考虑"）—— Pareto 前沿超体积贡献（近似）+ 净 Sharpe 归一 + 非支配指示。
- 外层仍是 GRPO：一批 MCTS rollout → 终端组合喂 NSGA-II + 组内优势 → 反思器更新 prior → 下一批。
- 置换表：组合与加入顺序无关，按 (frozenset(因子,方向,系数档), op) 共享 Q/N 并避免重复打分（不重复计入试验）。

每个终端组合的打分由外部 score_fn 提供（复用 group_search._score_combo，含封闭隔离与 TrialCounter）。
随机 rollout 用传入的 np.random.Generator，保证可复现。
"""

from __future__ import annotations

import math

import numpy as np

from alphaforge.core.numeric import hypervolume_2d

SIGN_CHOICES = (1, -1)          # 方向：经济先验 / 翻转
COEFF_CHOICES = (1.0, 2.0)      # 系数档（加权线性/分位）
OPS = ("linear", "interact", "rankmix")


def _sigmoid(x: float, scale: float = 3.0) -> float:
    try:
        return 1.0 / (1.0 + math.exp(-x / scale))
    except OverflowError:
        return 0.0 if x < 0 else 1.0


def _hv_contribution(point: dict, front: list[dict], keys: tuple) -> float | None:
    """新点相对前沿在 keys（恰 2 目标，越大越好）子空间的归一化超体积增量，范围约 [0,1]。

    被支配点贡献 0。各目标按 front∪{point} 的极差归一到 [0,1]，故面积天然有界。len(keys)!=2 返回 None。
    2D 超体积（参考点为归一空间原点）由 core.numeric.hypervolume_2d 计算。
    """
    if len(keys) != 2:
        return None
    kx, ky = keys
    pts = list(front) + [point]
    xs = [float(p[kx]) for p in pts]
    ys = [float(p[ky]) for p in pts]
    lox, hix = min(xs), max(xs)
    loy, hiy = min(ys), max(ys)
    rx = (hix - lox) or 1.0
    ry = (hiy - loy) or 1.0
    # 参考点取严格低于所有点（lo - 5% 极差），避免"刷新某目标下界的非支配点"归一化坐标落到 0、
    # 从而被误判为零增量。归一化到 [≈0.05, 1]，贡献仍有界且这类极值扩张点能拿到正增量。
    refx, refy = lox - 0.05 * rx, loy - 0.05 * ry
    spanx, spany = (hix - refx) or 1.0, (hiy - refy) or 1.0

    def norm(p):
        return ((float(p[kx]) - refx) / spanx, (float(p[ky]) - refy) / spany)

    front_n = [norm(p) for p in front]
    point_n = norm(point)
    base = hypervolume_2d(front_n, (0.0, 0.0))
    withp = hypervolume_2d(front_n + [point_n], (0.0, 0.0))
    return max(0.0, withp - base)


def blended_value(scored: dict, front_objs: list[dict], obj_keys: tuple, hv_keys: tuple | None = None) -> float:
    """混合价值（用户：超体积贡献 + 净Sharpe + 非支配 都要考虑），范围约 [0,1]。

    - frontier：奖励"推前沿"。优先用 2 目标子空间的【精确超体积增量】(hv_keys)；不可用时回退归一化改进近似。
    - sharpe：净 Sharpe 经 sigmoid 归一。
    - nd：是否不被当前前沿任一成员支配（NSGA 适应度的代理）。
    """
    if not scored.get("valid"):
        return 0.0
    o = scored["objectives"]
    sharpe_n = _sigmoid(float(o.get("net_sharpe", 0.0)))
    if not front_objs:
        return 0.6 * sharpe_n + 0.4   # 无前沿时以 Sharpe 为主，给基础分鼓励先建立前沿
    dominated = any(all(f[k] >= o[k] for k in obj_keys) and any(f[k] > o[k] for k in obj_keys) for f in front_objs)
    nd = 0.0 if dominated else 1.0
    frontier = None
    hk = hv_keys if (hv_keys and len(hv_keys) == 2) else (obj_keys[:2] if len(obj_keys) >= 2 else None)
    if hk:
        hv = _hv_contribution(o, front_objs, hk)               # 精确 2D 超体积增量（已归一到 [0,1]）
        if hv is not None:
            frontier = min(1.0, hv * 6.0)                     # 放大小增量后截断，与原代理量纲相当
    if frontier is None:                                       # 回退：归一化改进均值（单目标或异常时）
        fmax = {k: max(f[k] for f in front_objs) for k in obj_keys}
        improv = [max(0.0, (o[k] - fmax[k]) / (abs(fmax[k]) + 1e-6)) for k in obj_keys]
        frontier = min(1.0, sum(improv) / len(obj_keys) * 5.0)
    return 0.5 * frontier + 0.3 * sharpe_n + 0.2 * nd


class _Node:
    __slots__ = ("members", "finalized", "op", "N", "W", "children", "prior")

    def __init__(self, members: frozenset, finalized: bool = False, op: str | None = None):
        self.members = members      # frozenset of (fid, sign, coeff)
        self.finalized = finalized
        self.op = op
        self.N = 0
        self.W = 0.0
        self.children: dict = {}    # action -> _Node
        self.prior = 1.0

    @property
    def Q(self) -> float:
        return self.W / self.N if self.N > 0 else 0.0


def _combo_from_members(members: frozenset):
    """frozenset((fid,sign,coeff)) → (factors, signs, coeffs) 三件套。"""
    factors, signs, coeffs = [], {}, {}
    for fid, sign, coeff in sorted(members):
        factors.append(fid); signs[fid] = sign; coeffs[fid] = coeff
    return factors, signs, coeffs


def _refresh_priors(node: "_Node", prior_of) -> None:
    """用【当前轮】guidance 刷新已有树节点的 add-动作先验（跨轮持久树复用统计 N/Q，但先验随反思更新）。"""
    for action, child in node.children.items():
        if action[0] == "add":
            child.prior = prior_of(action[1], {m[0] for m in node.members})
        _refresh_priors(child, prior_of)


def run_mcts_round(seeds: list[dict], guidance: dict, archive_front: list[dict], obj_keys: tuple,
                   score_fn, n_evals: int, rng: np.random.Generator, score_cache: dict,
                   max_combo: int = 5, c_puct: float = 1.4, lens_families: set | None = None,
                   root: "_Node | None" = None) -> tuple[list[dict], "_Node"]:
    """跑一批 MCTS rollout，返回 (本批新打分的终端组合候选, 树根)。

    score_fn(factors, signs, coeffs, op) -> 评分 dict（含 valid/objectives/metrics…，复用 _score_combo）。
    score_cache：跨轮置换表 {combo_key: 评分 dict}，命中则不重复打分（不重复计入试验）。
    root：可选的跨轮持久树根（复用访问统计 N/Q）。每轮入口用当前 guidance 刷新已有节点先验。
    """
    pool = list(seeds)
    prefer = set(guidance.get("prefer_families", []))
    avoid = set(guidance.get("avoid_families", []))
    pairs = {tuple(sorted(p)) for p in guidance.get("promising_pairs", []) if len(p) == 2}
    ic_of = {s["factor_id"]: abs(s.get("train_ic") or 0.0) for s in pool}
    dir_of = {s["factor_id"]: s.get("direction", 1) for s in pool}
    fam_of = {s["factor_id"]: s.get("category") for s in pool}
    ic_max = max(ic_of.values(), default=1.0) or 1.0

    def prior_of(fid: str, partial: set) -> float:
        """先验 P：单因子 |IC| + 偏好家族 + 与已选构成强对 + lens 家族；规避家族压低。"""
        p = 0.3 + 0.7 * (ic_of.get(fid, 0.0) / ic_max)
        fam = fam_of.get(fid)
        if fam in prefer:
            p *= 1.5
        if avoid and fam in avoid:
            p *= 0.3
        if lens_families and fam in lens_families:
            p *= 1.3
        if any(tuple(sorted((fid, q))) in pairs for q in partial):
            p *= 1.6
        return p

    front_objs = [c["objectives"] for c in archive_front if c.get("objectives")]
    if root is None:
        root = _Node(frozenset())
    elif root.children:
        _refresh_priors(root, prior_of)   # 跨轮复用：用当前 guidance 刷新已有节点先验
    out: list[dict] = []

    def _score(members: frozenset, op: str) -> dict:
        factors, signs, coeffs = _combo_from_members(members)
        key = (frozenset(factors), op, tuple(sorted(signs.items())),
               tuple(sorted(round(coeffs[f], 2) for f in factors)))
        if key in score_cache:
            return score_cache[key]
        sc = score_fn(factors, signs, coeffs, op)
        sc = {**sc, "factors": factors, "signs": signs, "coeffs": coeffs, "op": op, "origin": "mcts"}
        score_cache[key] = sc
        out.append(sc)
        return sc

    def _actions(node: _Node) -> list:
        """非终端节点的动作：加一个(因子,方向,系数) 或（size≥2 时）收尾选 op。"""
        used = {fid for fid, _, _ in node.members}
        acts = []
        # 候选因子按先验 top-K 限制分支（progressive widening 的轻量版）
        cand = sorted((s["factor_id"] for s in pool if s["factor_id"] not in used),
                      key=lambda f: prior_of(f, used), reverse=True)[:8]
        for fid in cand:
            base = dir_of.get(fid, 1)
            acts.append(("add", fid, base, 1.0))            # 经济先验方向、系数1
            acts.append(("add", fid, -base, 1.0))           # 翻转方向（弱/反向探索）
            acts.append(("add", fid, base, 2.0))            # 加权 2×
        if len(node.members) >= 2:
            for op in OPS:
                acts.append(("fin", op))
        return acts

    for _ in range(max(1, n_evals)):
        if len(out) >= n_evals:
            break
        # ---- 选择 + 扩展 ----
        node = root
        path = [root]
        while True:
            if node.finalized:
                break
            if not node.children:                            # 首次到达：用动作初始化子节点（带先验）
                for a in _actions(node):
                    if a[0] == "add":
                        child = _Node(node.members | {(a[1], a[2], a[3])})
                        child.prior = prior_of(a[1], {m[0] for m in node.members})
                    else:
                        child = _Node(node.members, finalized=True, op=a[1])
                        child.prior = 1.0
                    node.children[a] = child
            if not node.children:
                break
            total_n = sum(ch.N for ch in node.children.values())
            a_best = max(node.children.items(),
                         key=lambda kv: kv[1].Q + c_puct * kv[1].prior * math.sqrt(total_n + 1) / (1 + kv[1].N))[0]
            node = node.children[a_best]
            path.append(node)
            if node.N == 0:                                  # 到达未访问节点 → 在此 rollout
                break

        # ---- rollout：从当前节点随机补全成终端并打分 ----
        members = set(node.members)
        op = node.op
        if not node.finalized:
            target = rng.integers(2, max_combo + 1)
            pool_ids = [s["factor_id"] for s in pool]
            guard = 0
            while len({m[0] for m in members}) < target and guard < 20:
                guard += 1
                fid = pool_ids[int(rng.integers(0, len(pool_ids)))]
                if fid in {m[0] for m in members}:
                    continue
                sign = dir_of.get(fid, 1) * (1 if rng.random() < 0.7 else -1)
                coeff = float(COEFF_CHOICES[int(rng.integers(0, len(COEFF_CHOICES)))])
                members.add((fid, sign, coeff))
            if len({m[0] for m in members}) < 2:
                continue
            op = OPS[int(rng.integers(0, len(OPS)))]
        scored = _score(frozenset(members), op or "linear")
        v = blended_value(scored, front_objs, obj_keys)

        # ---- 回传 ----
        for nd in path:
            nd.N += 1
            nd.W += v

    return out, root
