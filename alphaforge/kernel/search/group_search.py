"""GRPO 式群体因子组合搜索（研究循环内的 swarm 编排手段，不是独立模式）。

动机（用户意见）：原"找因子组合"是贪心前向、一遍过，太浅。改为：plan 之后在【组合构建】这一步
派出一组 agent 并行去找多因子组合，每个候选回测+显著性打分，再总结规律喂回下一轮，循环逼近——
"有点 GRPO 的意思"。

GRPO × NSGA-II 调和（reward 取多目标 Pareto）：
- 一组候选：每轮 N 个并行 proposer（按视角/lens 分工）各提若干多因子组合。
- 多目标 reward 向量（全部"越大越好"）：净 OOS RankIC、净 Sharpe、NW |t| 显著性、−最大回撤、−换手。
- NSGA-II 非支配排序 + 拥挤度：得到 Pareto 前沿分层与组内多样性。
- GRPO 组内相对优势：把 Pareto 等级转成标量 fitness，再 Â=(fitness−mean)/std；前沿成员为正例、
  被支配者为反例，reflector 做信用分配（边际 IC/家族频次）总结"规律"→更新下一轮指导（in-context 策略更新）。
- KL 锚（GRPO 参考策略约束）的等价物：用 B-2 对抗 critic 把"无机制/只在统计上成立"的组合挡掉，防 reward hacking。
- 封闭隔离：全程只在 research（train+val + purged walk-forward）上打分；holdout 物理切出，末尾仅评一次。
- 试验计数：每个候选计入全局 TrialCounter，供 DSR 用真实大基数紧缩。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from alphaforge.config import AppConfig
from alphaforge.core.governance.protocol import physical_split
from alphaforge.core.utils import get_logger
from alphaforge.kernel.runtime import combine, toolkit
from alphaforge.kernel.subagents.swarm import LENSES

from alphaforge.kernel import io as events
from alphaforge.kernel import llm

log = get_logger("alphaforge.kernel.search.group_search")

# 多目标键（全部"越大越好"；展示时把 neg_* 还原为回撤/换手的正值）
OBJ_KEYS = ("net_oos_ic", "net_sharpe", "nw_t", "neg_max_dd", "neg_turnover")
OBJ_LABEL = {"net_oos_ic": "净OOS IC", "net_sharpe": "净Sharpe", "nw_t": "NW |t|",
             "neg_max_dd": "−最大回撤", "neg_turnover": "−换手"}

# reward 口径（用户：reward 定义有多种，不只 Sharpe）：选择 Pareto 非支配排序所用的目标子集
REWARD_MODES = {
    "multi": OBJ_KEYS,                                          # 五目标（默认）
    "sharpe": ("net_sharpe",),                                 # 仅净 Sharpe（单目标）
    "ic_sharpe": ("net_oos_ic", "net_sharpe"),                # 样本外 IC + 净 Sharpe
    "risk_adjusted": ("net_sharpe", "neg_max_dd", "neg_turnover"),   # 风险调整（Sharpe/回撤/换手）
    "significant": ("net_oos_ic", "net_sharpe", "nw_t"),      # 偏重显著性
}


# ---------- NSGA-II 非支配排序 + 拥挤度 ----------

def _dominates(a: dict, b: dict, keys: tuple = OBJ_KEYS) -> bool:
    """a 支配 b：所有目标 a≥b 且至少一个 a>b（目标均越大越好）。keys 为生效的 reward 目标子集。"""
    ge = all(a[k] >= b[k] for k in keys)
    gt = any(a[k] > b[k] for k in keys)
    return ge and gt


def non_dominated_sort(objs: list[dict], keys: tuple = OBJ_KEYS) -> list[int]:
    """对一组目标向量做非支配排序，返回每个候选的前沿等级（0=Pareto 前沿，越大越差）。"""
    n = len(objs)
    rank = [0] * n
    dominated_by = [0] * n          # 被多少个支配
    dominates_set: list[list[int]] = [[] for _ in range(n)]
    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            if _dominates(objs[i], objs[j], keys):
                dominates_set[i].append(j)
            elif _dominates(objs[j], objs[i], keys):
                dominated_by[i] += 1
    front = [i for i in range(n) if dominated_by[i] == 0]
    cur = 0
    while front:
        nxt = []
        for i in front:
            rank[i] = cur
            for j in dominates_set[i]:
                dominated_by[j] -= 1
                if dominated_by[j] == 0:
                    nxt.append(j)
        front = nxt
        cur += 1
    return rank


def crowding_distance(objs: list[dict], idxs: list[int], keys: tuple = OBJ_KEYS) -> dict[int, float]:
    """对同一前沿内的候选算拥挤度（NSGA-II），端点为 inf，保证多样性。"""
    dist = {i: 0.0 for i in idxs}
    if len(idxs) <= 2:
        return {i: float("inf") for i in idxs}
    for k in keys:
        ordered = sorted(idxs, key=lambda i: objs[i][k])
        lo, hi = objs[ordered[0]][k], objs[ordered[-1]][k]
        span = hi - lo
        if span <= 0:
            continue   # 该目标恒定：稳定排序的首尾并非真实边界，不得标 inf（否则污染内部解）
        dist[ordered[0]] = dist[ordered[-1]] = float("inf")
        for p in range(1, len(ordered) - 1):
            dist[ordered[p]] += (objs[ordered[p + 1]][k] - objs[ordered[p - 1]][k]) / span
    return dist


def group_advantage(cands: list[dict], keys: tuple = OBJ_KEYS) -> None:
    """就地写入每个候选的 rank / crowding / fitness / advantage（GRPO 组内相对优势）。

    fitness = (最大等级 − rank) + 归一化拥挤度；advantage = (fitness − mean)/std。
    """
    valid = [c for c in cands if c.get("valid")]
    if not valid:
        for c in cands:
            c["rank"] = None; c["crowding"] = 0.0; c["fitness"] = 0.0; c["advantage"] = 0.0
        return
    objs = [c["objectives"] for c in valid]
    ranks = non_dominated_sort(objs, keys)
    max_rank = max(ranks)
    # 各前沿内拥挤度
    crowd = {}
    for r in set(ranks):
        idxs = [i for i, rr in enumerate(ranks) if rr == r]
        crowd.update(crowding_distance(objs, idxs, keys))
    for i, c in enumerate(valid):
        c["rank"] = int(ranks[i])
        cd = crowd[i]
        c["crowding"] = 999.0 if cd == float("inf") else round(float(cd), 4)
        c["fitness"] = (max_rank - ranks[i]) + min(c["crowding"], 5.0) / 10.0
    fits = np.array([c["fitness"] for c in valid], dtype="float64")
    mu, sd = float(fits.mean()), float(fits.std(ddof=0))
    for c in valid:
        c["advantage"] = round((c["fitness"] - mu) / sd, 4) if sd > 1e-12 else 0.0
    for c in cands:
        if not c.get("valid"):
            c.setdefault("rank", None); c.setdefault("crowding", 0.0)
            c.setdefault("fitness", 0.0); c.setdefault("advantage", -1.0)


# ---------- 组合算子（更大的搜索空间：方向可搜 + 线性/非线性/分位 链式组合）----------

OPS = ("linear", "interact", "rankmix")


def _compose(work: pd.DataFrame, cols: list[str], signs: dict[str, int], op: str,
             coeffs: dict[str, float] | None = None) -> pd.Series:
    """把多个 _z 列按 signs(方向，可搜) + coeffs(各子项系数，可搜) + op(组合算子) 合成一个 Series。

    - linear：有符号 × 系数 的加权均值（系数可搜，取代等权约束 —— 用户意图）。
    - interact：有符号 z 的逐元素乘积后横截面标准化（非线性交互；系数对乘积不改变排序，故略）。
    - rankmix：有符号横截面分位的【加权】均值（单调稳健 + 系数）。
    方向 signs 允许翻转,以便"弱/反向因子在多重组合后产生不同效果"。
    """
    w = {c: abs(float((coeffs or {}).get(c, 1.0))) or 1.0 for c in cols}
    sec = work["_sec"] if "_sec" in work.columns else None   # 预计算整数截面键（仅在键无 NaN 时存在），分组提速
    if op == "interact":
        prod = None
        for c in cols:
            z = pd.to_numeric(work[c], errors="coerce") * signs.get(c, 1)
            prod = z if prod is None else prod * z
        return toolkit.standardize_column(work.assign(_v=prod), "_v", gkey=sec)
    if op == "rankmix":
        gk = sec if sec is not None else [work["trade_date"], work["minute"]]
        parts = [(pd.to_numeric(work[c], errors="coerce") * signs.get(c, 1)).groupby(gk, sort=False).rank(pct=True) * w[c]
                 for c in cols]
        return pd.concat(parts, axis=1).sum(axis=1) / sum(w.values())
    # linear（加权）：Σ w·sign·z / Σ|w|
    parts = [pd.to_numeric(work[c], errors="coerce") * signs.get(c, 1) * w[c] for c in cols]
    return pd.concat(parts, axis=1).sum(axis=1) / sum(w.values())


# ---------- 候选评分（只读 research；多目标向量）----------

def _score_combo(work: pd.DataFrame, cols: list[str], signs: dict[str, int], op: str,
                 scheme: str, cfg: AppConfig, rb: str, rs: str, counter,
                 coeffs: dict[str, float] | None = None, need_nw: bool = True,
                 fwd_frame: pd.DataFrame | None = None, fwd_nl: pd.DataFrame | None = None) -> dict:
    """在 research 工作副本上给一个组合打分（多目标）。修改临时列 __combo（单线程协调者调用）。

    调用方已保证 len(cols)>=2；每次进入即计一次全局试验（与 cid 同边界，杜绝计数发散）。
    组合按 signs(可搜方向)+coeffs(可搜系数)+op(线性/非线性/分位) 合成 —— 不预筛单因子显著性/方向。

    need_nw=False 时跳过每候选的 NW 显著性回归（当 reward 口径不含 nw_t，其值不参与 Pareto 排序，
    省去开销；前沿组合的 NW+Fama-MacBeth 显著性仍在末尾统一计算并展示）。
    fwd_frame 为预计算的候选无关前向收益帧（(trade_date,symbol,fwd_ret,buy_ok)），避免逐候选重算。
    """
    res = {"valid": False, "objectives": {k: 0.0 for k in OBJ_KEYS}, "metrics": {}, "survives": None}
    if counter is not None:
        counter.add("group_search", 1)
    try:
        work["__combo"] = _compose(work, cols, signs, op, coeffs)
    except Exception as e:  # noqa: BLE001
        res["reason"] = f"合成失败:{e}"
        return res
    # 1) 净 OOS RankIC（purged walk-forward，仅 research 内）；前向帧候选无关，下推复用避免逐折重算
    wf = toolkit.walk_forward(work, "__combo", rb, rs, n_folds=4, embargo=1, fwd_frame=fwd_frame)
    net_oos_ic = wf.get("oos_ic_mean")
    # 2) 组合净收益 / Sharpe / 最大回撤 / 换手（rank 加权 + 换手惩罚）；前向价候选无关，下推复用
    from alphaforge.core.backtest.portfolio import build_portfolio
    port = build_portfolio(work, "__combo", rb, rs, top_quantile=0.10, direction=1,
                           scheme=scheme, cost=cfg.cost.to_model(), fwd_nl=fwd_nl)
    summ = port.get("summary") or {}
    nr = summ.get("net_realized") or {}
    net_sharpe = nr.get("sharpe")
    net_ret = nr.get("mean_return")
    n_days = nr.get("n")
    max_dd = summ.get("net_realized_max_drawdown")
    turnover = summ.get("mean_turnover")
    eff_holdings = summ.get("mean_eff_holdings")
    # 3) 显著性（NW HAC t）：组合已方向归一为"越大越好"，仅奖励正向显著（max(t,0)），不奖励反向噪声
    nw_t = 0.0
    if need_nw:
        try:
            fwd = fwd_frame if fwd_frame is not None else combine._forward_ret_frame(work, rb, rs)
            fbuy = work.loc[work["minute"].eq(rb), ["trade_date", "symbol", "__combo"]].drop_duplicates(["trade_date", "symbol"])
            merged = fbuy.merge(fwd, on=["trade_date", "symbol"], how="inner")
            merged = merged[merged["buy_ok"].fillna(False)].rename(columns={"__combo": "f", "fwd_ret": "r"})
            sig = toolkit.significance(merged, "f", "r", rb, rs)
            nw_t = max(float((sig.get("rank_ic_nw") or {}).get("t_nw") or 0.0), 0.0)
        except Exception:  # noqa: BLE001
            nw_t = 0.0
    # 4) 对抗 critic（KL-to-prior 等价：无机制/统计噪声挡掉）；n_periods 用真实交易日数而非折数
    crit = toolkit.critique({
        "name": "combo", "expected_sign": 1, "net_return": net_ret,
        "oos_ic": net_oos_ic, "oos_sign_consistency": wf.get("oos_sign_consistency"),
        "mean_turnover": turnover, "eff_holdings": eff_holdings,
        "n_periods": n_days,
        "nw_t_research": (nw_t if need_nw else None),   # 研究段显著性软门控（PIT 安全；need_nw 时才有意义）
    })
    survives = crit.get("survives")
    objectives = {
        "net_oos_ic": float(net_oos_ic) if net_oos_ic is not None else -1.0,
        "net_sharpe": float(net_sharpe) if net_sharpe is not None else -10.0,
        "nw_t": float(nw_t),
        "neg_max_dd": -float(max_dd) if max_dd is not None else -1.0,
        "neg_turnover": -float(turnover) if turnover is not None else -1.0,
    }
    enough_sample = (n_days is not None and n_days >= 15)   # 样本过短的回撤/Sharpe 不可信，排除出前沿
    res.update({
        "valid": bool(survives and net_oos_ic is not None and net_sharpe is not None and enough_sample),
        "objectives": objectives, "survives": bool(survives),
        "metrics": {"net_oos_ic": net_oos_ic, "net_sharpe": net_sharpe, "net_return": net_ret,
                    "n_days": n_days, "nw_t": round(nw_t, 3), "max_drawdown": max_dd, "turnover": turnover,
                    "eff_holdings": eff_holdings, "oos_sign_consistency": wf.get("oos_sign_consistency")},
        "critique": crit,
    })
    return res


# ---------- 提议器（并行 proposer = swarm 工人；LLM + 离线确定性）----------

def _pool_seeds(research: pd.DataFrame, registry, windows, rb: str, rs: str) -> list[dict]:
    """因子池在 train 段的 IC 排名（只读 research，作 proposer/reflector 的依据）。"""
    seeds = []
    for fid in registry.ids():
        col = fid + "_z"
        if col not in research.columns:
            continue
        tic = toolkit.window_ic(research, col, windows.train, rb, rs)
        if tic is not None:
            seeds.append({"factor_id": fid, "col": col, "category": registry.spec(fid).category,
                          "train_ic": round(float(tic), 5),
                          "direction": registry.spec(fid).default_direction})
    seeds.sort(key=lambda s: abs(s["train_ic"]), reverse=True)
    return seeds


def _expand_lenses(n: int) -> list[dict]:
    """构造 n 个并行视角 Agent。前 6 个用内置不同经济视角；超过部分以基础视角的【多样化副本】扩展：
    每个副本带不同 seed_offset，使离线 proposer 走不同搜索轨迹（链长/旋转/算子/方向错开），并在 focus 追加
    变体提示使 LLM 提案错开。更多 agent 拓宽群体采样面；重复组合由全局去重消解（不重复计入试验，计数诚实）。
    n≤6 时行为与原 LENSES[:n] 等价（seed_offset=0、名称/id 不变）。"""
    base = LENSES
    out: list[dict] = []
    for i in range(max(1, n)):
        b = base[i % len(base)]
        v = i // len(base)
        lens = {**b, "id": i + 1, "seed_offset": v * 13}
        if v > 0:
            lens["name"] = f"{b['name']}·{v + 1}"
            lens["focus"] = f"{b['focus']}（变体{v + 1}：与同视角其他副本错开，偏好不同链长/算子/方向子集，扩大采样面）"
        out.append(lens)
    return out


def _propose_offline(lens: dict, seeds: list[dict], guidance: dict, n: int, round_idx: int,
                     max_combo: int = 5) -> list[dict]:
    """离线确定性 proposer：更大的搜索空间 —— 变长度(2..max_combo) × 多算子(linear/interact/rankmix)
    × 可翻转方向 × 弱因子建材。不按单因子显著性预筛,弱/反向因子在组合后可能有效（用户意图）。

    ro = round_idx + lens.seed_offset：同一基础视角的不同副本以 seed_offset 错开搜索轨迹，使 >6 个 agent
    各自探索不同区域而非完全重复（>6 视角扩展）。"""
    ro = round_idx + int(lens.get("seed_offset", 0))
    avoid = set(guidance.get("avoid_families", []))
    fam = set(lens.get("families", ()))
    pool = [s for s in seeds if s["category"] not in avoid] or list(seeds)
    in_lens = [s for s in pool if s["category"] in fam] or pool
    prefer = set(guidance.get("prefer_families", []))
    cross = [s for s in pool if s["category"] in prefer and s["category"] not in fam]
    weak = sorted(pool, key=lambda s: abs(s["train_ic"]))[:6]    # 最弱的几个作"建材",专门用于链式探索
    dir_of = {s["factor_id"]: s["direction"] for s in seeds}
    out = []
    for k in range(n):
        size = 2 + ((ro + k) % (max_combo - 1))                  # 2..max_combo：更长的链
        rot = (ro * 2 + k) % max(1, len(in_lens))
        picks: list[str] = []
        for s in in_lens[rot:] + in_lens[:rot]:
            if s["factor_id"] not in picks:
                picks.append(s["factor_id"])
            if len(picks) >= size:
                break
        if cross and len(picks) < size + 1:                      # 跨类
            picks.append(cross[(ro + k) % len(cross)]["factor_id"])
        for pr in guidance.get("promising_pairs", [])[:1]:       # 沿用上一轮强对
            for fid in pr:
                if fid not in picks and len(picks) < max_combo:
                    picks.append(fid)
        if k % 2 == 1 and weak:                                  # 奇数候选掺一个弱因子建材
            wf = weak[(ro + k) % len(weak)]["factor_id"]
            if wf not in picks and len(picks) < max_combo:
                picks.append(wf)
        picks = list(dict.fromkeys(picks))[:max_combo]
        if len(picks) < 2:
            continue
        op = OPS[(ro + k) % len(OPS)]
        signs: dict[str, int] = {}
        if k % 2 == 1:                                           # 方向探索：翻转子集里 |IC| 最小因子
            sub = [f for f in picks if f in dir_of]
            if sub:
                wfid = min(sub, key=lambda f: abs(next((s["train_ic"] for s in seeds if s["factor_id"] == f), 0)))
                signs[wfid] = -dir_of.get(wfid, 1)
        out.append({"factors": picks, "scheme": "rank", "op": op, "signs": signs, "lens": lens["name"],
                    "rationale": f"{lens['focus']} · {op}{'·翻转' if signs else ''}（第{round_idx}轮）", "origin": "offline"})
    seen, uniq = set(), []
    for c in out:
        key = (frozenset(c["factors"]), c["op"], tuple(sorted(c["signs"].items())))
        if key not in seen:
            seen.add(key); uniq.append(c)
    return uniq[:n]


def _propose_llm(lens: dict, seeds: list[dict], guidance: dict, n: int, cfg: AppConfig, model: str) -> list[dict]:
    import json
    pool_txt = "\n".join(f"- {s['factor_id']}（{s['category']}, train_ic={s['train_ic']}）" for s in seeds[:24])
    g = json.dumps({"prefer_families": guidance.get("prefer_families", []),
                    "avoid_families": guidance.get("avoid_families", []),
                    "promising_pairs": guidance.get("promising_pairs", []),
                    "notes": guidance.get("notes", "")}, ensure_ascii=False)
    sys = ("你是 A 股分钟线多因子组合研究员（swarm 工人）。只输出 JSON 数组，不写散文。"
           "目标是找在扣成本后净收益、样本外 IC、显著性、低回撤、低换手上都好的【多因子组合】。")
    prompt = (f"你的视角：{lens['name']} —— {lens['focus']}\n"
              f"可用因子池（含训练段 IC，弱因子也是合法建材）：\n{pool_txt}\n"
              f"上一轮总结的规律（指导）：{g}\n\n"
              f"请提出 {n} 个【多因子组合】候选,大胆探索更大的空间：每个 2-5 个因子,可跨类、可用弱因子;\n"
              "op 可选 linear(等权)/interact(逐元素相乘的非线性交互,弱因子相乘可能产生新效果)/rankmix(分位混合);\n"
              "flip 列出需要【反向】的因子(初看方向不对的因子组合后也可能有效);\n"
              '输出 JSON 数组,每项：{"factors":["fid",...],"op":"linear|interact|rankmix","flip":["fid",...],"rationale":"一句机制"}。')
    text = llm.complete(prompt, sys, cfg.agent.provider, model, timeout=90)
    valid_ids = {s["factor_id"] for s in seeds}
    dir_of = {s["factor_id"]: s["direction"] for s in seeds}
    out = []
    for s in llm.parse_specs(text or ""):
        if not isinstance(s, dict):
            continue
        facs = [f for f in (s.get("factors") or []) if f in valid_ids]
        facs = list(dict.fromkeys(facs))[:5]
        if len(facs) < 2:
            continue
        op = s.get("op") if s.get("op") in OPS else "linear"
        flip = [f for f in (s.get("flip") or []) if f in facs]
        signs = {f: -dir_of.get(f, 1) for f in flip}
        out.append({"factors": facs, "scheme": "rank", "op": op, "signs": signs, "lens": lens["name"],
                    "rationale": str(s.get("rationale", ""))[:120], "origin": "llm"})
    return out[:n]


# ---------- Reflector：信用分配 + 规律总结 → 下一轮指导 ----------

def _reflect(front: list[dict], dominated: list[dict], registry, cfg: AppConfig,
             use_llm: bool, model: str) -> dict:
    """从 Pareto 前沿（正例）与被支配者（反例）总结规律，更新下一轮指导（in-context 策略更新）。"""
    from collections import Counter

    def fam_counter(cands):
        c = Counter()
        for cand in cands:
            for fid in cand["factors"]:
                try:
                    c[registry.spec(fid).category] += 1
                except Exception:  # noqa: BLE001
                    pass
        return c

    fc, dc = fam_counter(front), fam_counter(dominated)
    fronts_total = max(1, sum(fc.values()))
    prefer = [fam for fam, n in fc.most_common() if n / fronts_total >= 0.15 and fc[fam] >= dc.get(fam, 0)]
    avoid = [fam for fam in dc if dc[fam] >= 2 and fc.get(fam, 0) == 0]
    # promising pairs：前沿中共现的因子对
    pair_c = Counter()
    for cand in front:
        fs = sorted(set(cand["factors"]))
        for i in range(len(fs)):
            for j in range(i + 1, len(fs)):
                pair_c[(fs[i], fs[j])] += 1
    promising = [list(p) for p, _ in pair_c.most_common(3)]
    notes = (f"前沿偏好家族 {prefer or '—'}；规避 {avoid or '—'}；"
             f"共现强对 {['+'.join(p) for p in promising] or '—'}。")
    guidance = {"prefer_families": prefer, "avoid_families": avoid,
                "promising_pairs": promising, "notes": notes}
    if use_llm and front:
        import json
        sys = "你是多因子组合研究的反思器。只输出一个 JSON 对象，不写散文。"
        ex = [{"factors": c["factors"], "obj": {k: round(c["objectives"][k], 4) for k in OBJ_KEYS}} for c in front[:6]]
        prompt = ("根据 Pareto 前沿组合（正例）总结下一轮该如何找更好的组合。\n"
                  f"前沿正例：{json.dumps(ex, ensure_ascii=False)}\n"
                  f"机械统计规律：{json.dumps(guidance, ensure_ascii=False)}\n"
                  '输出 JSON：{"prefer_families":[...],"avoid_families":[...],"promising_pairs":[[fid,fid],...],"notes":"一句话规律"}。')
        text = llm.complete(prompt, sys, cfg.agent.provider, model, timeout=60)
        if text:
            s, e = text.find("{"), text.rfind("}")
            if s >= 0 and e > s:
                try:
                    o = json.loads(text[s:e + 1])
                    if isinstance(o, dict):
                        guidance["notes"] = str(o.get("notes", guidance["notes"]))[:200]
                        if isinstance(o.get("promising_pairs"), list) and o["promising_pairs"]:
                            guidance["promising_pairs"] = o["promising_pairs"][:3]
                        guidance["llm_refined"] = True
                except (json.JSONDecodeError, TypeError):
                    pass
    return guidance


# ---------- 主循环 ----------

def run_group_search(panel: pd.DataFrame, registry, cfg: AppConfig, rb: str, rs: str,
                     max_rounds: int = 20, per_lens: int = 3, n_lenses: int = 6,
                     use_llm: bool = False, model: str = "", counter=None,
                     patience: int = 6, max_candidates: int = 400, search_mode: str = "grpo",
                     reward_mode: str = "multi", mcts_c_puct: float = 1.4, mcts_max_combo: int = 5,
                     ledger=None, gate=None) -> dict:
    """GRPO 式群体组合搜索主循环。panel 含各基因子 _z 列。返回 Pareto 前沿 + 轨迹 + 封闭评估。

    search_mode：'grpo' = 多视角并行群体采样（默认）；'grpo_mcts' = PUCT 蒙特卡洛树搜索内层
    （增量构造链 + 反思器先验 + 超体积/Sharpe/非支配 混合价值 + 置换表，AlphaZero 风味）。

    sealed 护栏路径（可选）：``ledger``（SealedOnceLedger）与 ``gate``（KernelGate）同时给出时，
    末尾对归档 Pareto 前沿的封闭评估经 ``sealed_eval_once`` 包裹，键 = content_hash(panel_fingerprint(holdout),
    windows.sealed, card_set_hash)，并要求一枚 ``sealed_eval`` 能力令牌；二次封闭评估抛 SealedViolation。
    二者为 None 时保持原内存控制流（封闭段仅靠单趟控制流评一次）。
    """
    import numpy as _np

    from alphaforge.core.governance.sealed import split_windows, window_ic

    windows = split_windows(panel)
    research, holdout = physical_split(panel, windows.sealed[0])   # M-5 物理隔离
    seeds = _pool_seeds(research, registry, windows, rb, rs)
    if len(seeds) < 2:
        wd = windows.as_dict()
        tds = pd.Index(pd.Series(panel["trade_date"].unique()).sort_values())
        n_train = int(((tds >= wd["train"][0]) & (tds <= wd["train"][1])).sum()) if wd.get("train") else 0
        return {"error": "可用因子不足以组合", "pareto_front": [], "rounds": [],
                "diagnostic": {"reason": (f"可用于组合的种子因子不足 2 个（研究段约 {n_train} 个交易日，"
                                          "单因子 IC 在过短窗口上多为不可估计）。请改用交易日更充足的区间后重跑。"),
                               "n_candidates_evaluated": 0, "n_valid": 0, "train_days": n_train,
                               "val_days": 0, "sealed_days": 0, "min_required_days": 15}}
    reward_keys = REWARD_MODES.get(reward_mode, OBJ_KEYS)         # reward 口径 → 生效目标子集

    lenses = _expand_lenses(n_lenses)
    guidance = {"prefer_families": [s["category"] for s in seeds[:3]], "avoid_families": [],
                "promising_pairs": [], "notes": "初始：以训练段最强家族为先验。"}
    archive: list[dict] = []           # 跨轮非支配归档
    archive_keys: set = set()
    rounds_log: list[dict] = []
    work = research.copy()             # 单一工作副本（协调者单线程评分，复用临时列）
    # 预计算整数截面键，供 _compose(rankmix/interact) 与 standardize 复用，免去对 object-string
    # [trade_date,minute] 反复 factorize/构造 MultiIndex。仅在键无 NaN 时启用，保证与字符串分组逐元素等价
    # （NaN 键会被 ngroup 并成 -1 伪组，故有 NaN 时回退字符串路径，由各函数的 dropna 语义正确处理）。
    if not work[["trade_date", "minute"]].isna().to_numpy().any():
        work["_sec"] = work.groupby(["trade_date", "minute"], sort=False).ngroup()
    no_improve = 0
    cid = 0
    best_frontier = -1e9               # 已见最优前沿 reward（净 Sharpe），用于"前沿是否推进"的早停
    prev_front_size = 0
    archive_front: list[dict] = []     # 当前归档 Pareto 前沿（MCTS 价值需用其算超体积贡献）
    rng = _np.random.default_rng(getattr(cfg, "seed", 20260618) or 20260618)   # rollout 随机源，固定可复现
    mcts_cache: dict = {}              # 置换表：同一组合不重复打分（不重复计入试验）

    # 性能：候选无关的前向收益帧预计算一次（供 nw_t 分支复用，避免逐候选重算）；
    # nw_t 仅在其入选 reward 口径时计算（否则不参与 Pareto，省 NW 回归；前沿末尾仍统一算显著性）。
    need_nw = "nw_t" in reward_keys
    fwd_all = combine._forward_ret_frame(work, rb, rs)
    from alphaforge.core.backtest.portfolio import name_level_fwd
    fwd_nl_all = name_level_fwd(work, rb, rs, sell_postpone=True)   # 候选无关前向价帧，供 build_portfolio 复用
    score_cache: dict = {}             # 全局打分缓存：同一 canonical 签名跨轮命中复用，不重复计试验

    def _canon_key(cols, signs, op, scheme, coeffs):
        # scheme 影响 build_portfolio 的净 Sharpe/换手/回撤，必须进缓存签名（防未来把 scheme 纳入搜索维度时误命中）
        return (frozenset(cols), op, scheme,
                tuple(sorted((c, int(signs.get(c, 1))) for c in cols)),
                tuple(sorted((c, round(float((coeffs or {}).get(c, 1.0)), 2)) for c in cols)))

    def _score_cached(cols, signs, op, scheme, coeffs):
        key = _canon_key(cols, signs, op, scheme, coeffs)
        hit = score_cache.get(key)
        if hit is not None:
            return hit
        sc = _score_combo(work, cols, signs, op, scheme, cfg, rb, rs, counter, coeffs,
                          need_nw=need_nw, fwd_frame=fwd_all, fwd_nl=fwd_nl_all)
        score_cache[key] = sc
        return sc

    events.emit("phase", "组合构建 · GRPO 群体搜索", phase="组合构建·GRPO", level="good",
                thinking=("派出多视角 proposer 并行找多因子组合 → 各自回测/显著性多目标打分 → "
                          "NSGA-II 非支配排序 + GRPO 组内优势 → 反思器总结规律喂回下一轮，循环逼近。"),
                detail=f"因子池 {len(seeds)} · 视角 {len(lenses)} · 每视角 {per_lens} · 最多 {max_rounds} 轮 · "
                       f"目标 {'/'.join(OBJ_LABEL[k] for k in OBJ_KEYS)}")

    sink = events.get_sink()   # 线程池工作线程不继承 thread-local sink，须显式传入（否则 emit 被静默丢弃）

    def _score_by_fid(factors, signs_fid, coeffs_fid, op):
        """供 MCTS 调用：fid 维度 → 列维度，复用 _score_combo（计数 + 封闭隔离一致）。"""
        cols = [registry.spec(f).factor_id + "_z" for f in factors if (f + "_z") in work.columns]
        if len(cols) < 2:
            return {"valid": False, "objectives": {k: 0.0 for k in OBJ_KEYS}, "metrics": {}, "survives": None}
        signs = {registry.spec(f).factor_id + "_z": signs_fid.get(f, registry.spec(f).default_direction)
                 for f in factors if (f + "_z") in work.columns}
        coeffs = {registry.spec(f).factor_id + "_z": float(coeffs_fid.get(f, 1.0))
                  for f in factors if (f + "_z") in work.columns}
        return _score_cached(cols, signs, op, "rank", coeffs)

    for rnd in range(max_rounds):
        round_cands: list[dict] = []
        if search_mode == "grpo_mcts":
            # MCTS 内层：PUCT 树搜索增量构造组合，反思 guidance 作先验，超体积/Sharpe/非支配 混合价值
            from alphaforge.kernel.search.mcts import run_mcts_round
            events.emit("tool", f"MCTS 树搜索 · 第 {rnd} 轮", phase="组合构建·GRPO", method="puct",
                        worker=1, thinking="沿好前缀因子链深入（PUCT），反思规律作先验，超体积贡献回传。")
            n_evals = per_lens * max(1, n_lenses)
            # 每轮重置树：A/B 实验（5 seed×20 轮）显示跨轮持久化在当前搜索规模下与重置完全等价
            # （front_size 与 best_net_sharpe 逐 seed 一致），故保留更简单的重置语义；持久化能力仍在 mcts.py 备用。
            scored, _ = run_mcts_round(seeds, guidance, archive_front, reward_keys, _score_by_fid,
                                       n_evals=n_evals, rng=rng, score_cache=mcts_cache,
                                       max_combo=mcts_max_combo, c_puct=mcts_c_puct,
                                       lens_families=None, root=None)
            for sc in scored:
                cid += 1
                cand = {**sc, "id": f"combo_{cid}", "scheme": "rank", "lens": "MCTS"}
                round_cands.append(cand)
                events.emit("result" if cand.get("valid") else "info",
                            f"组合 {'+'.join(cand['factors'])}", phase="组合构建·GRPO", worker=1,
                            level="good" if cand.get("valid") else "warn",
                            metrics={"净OOS IC": (cand.get("metrics") or {}).get("net_oos_ic"),
                                     "净Sharpe": (cand.get("metrics") or {}).get("net_sharpe"),
                                     "NW t": (cand.get("metrics") or {}).get("nw_t")})
        else:
            # 1) 并行 proposer（swarm 工人）
            def _propose(lens):
                events.set_sink(sink)   # 指向协调者的共享 sink，使工人事件进入泳道
                events.emit("tool", f"工人[{lens['name']}] 提议组合", phase="组合构建·GRPO", method="proposer",
                            worker=lens["id"], worker_name=lens["name"], thinking=lens["focus"])
                if use_llm:
                    cands = _propose_llm(lens, seeds, guidance, per_lens, cfg, model)
                    if not cands:
                        cands = _propose_offline(lens, seeds, guidance, per_lens, rnd, max_combo=mcts_max_combo)
                else:
                    cands = _propose_offline(lens, seeds, guidance, per_lens, rnd, max_combo=mcts_max_combo)
                return lens, cands

            with ThreadPoolExecutor(max_workers=min(len(lenses), 6)) as ex:
                proposed = list(ex.map(_propose, lenses))
            events.set_sink(sink)   # 回到协调者线程

            # 2) 评分（协调者单线程，多目标）+ 去重（本轮内）
            seen_round: set = set()
            for lens, cands in proposed:
                for c in cands:
                    cols = [registry.spec(f).factor_id + "_z" for f in c["factors"] if (f + "_z") in work.columns]
                    if len(cols) < 2:
                        continue   # 因子列缺失不足以成组合：跳过、不计 cid/试验，保证计数与候选数一致
                    op = c.get("op", "linear")
                    signs = {registry.spec(f).factor_id + "_z":
                             (c.get("signs") or {}).get(f, registry.spec(f).default_direction)
                             for f in c["factors"] if (f + "_z") in work.columns}
                    coeffs = {registry.spec(f).factor_id + "_z": float((c.get("coeffs") or {}).get(f, 1.0))
                              for f in c["factors"] if (f + "_z") in work.columns}
                    key = (frozenset(cols), op, tuple(sorted(signs.items())), tuple(sorted(round(v, 2) for v in coeffs.values())))
                    if key in seen_round:
                        continue
                    seen_round.add(key)
                    sc = _score_cached(cols, signs, op, c["scheme"], coeffs)
                    cid += 1
                    cand = {**c, "id": f"combo_{cid}", **sc}
                    round_cands.append(cand)
                    events.emit("result" if cand.get("valid") else "info",
                                f"组合 {'+'.join(c['factors'])}", phase="组合构建·GRPO", worker=lens["id"], worker_name=lens["name"],
                                level="good" if cand.get("valid") else "warn",
                                detail=("过 critic" if cand.get("survives") else "被 critic 否决") if sc.get("survives") is not None else sc.get("reason", ""),
                                metrics={"净OOS IC": (sc["metrics"] or {}).get("net_oos_ic"),
                                         "净Sharpe": (sc["metrics"] or {}).get("net_sharpe"),
                                         "NW t": (sc["metrics"] or {}).get("nw_t")})

        # 3) GRPO 组内优势（NSGA-II 等级 → fitness → advantage）
        group_advantage(round_cands, reward_keys)

        # 4) 并入跨轮归档并重新非支配
        added = 0
        for c in round_cands:
            if not c.get("valid"):
                continue
            key = (frozenset(c["factors"]), c.get("op", "linear"), tuple(sorted((c.get("signs") or {}).items())),
                   tuple(sorted(round(float(v), 2) for v in (c.get("coeffs") or {}).values())))
            if key in archive_keys:
                continue
            archive_keys.add(key)
            archive.append(c)
            added += 1
        front_idx = [i for i, r in enumerate(non_dominated_sort([c["objectives"] for c in archive], reward_keys) if archive else [])
                     if r == 0] if archive else []
        archive_front = [archive[i] for i in front_idx]

        # 5) 反思器：信用分配 + 规律 → 下一轮指导
        dominated = [c for c in round_cands if c.get("valid") and (c.get("rank") or 0) > 0]
        round_front = [c for c in round_cands if c.get("valid") and (c.get("rank") == 0)]
        guidance = _reflect(round_front or archive_front, dominated, registry, cfg, use_llm, model)

        best = max((c for c in archive), key=lambda c: c["objectives"]["net_sharpe"], default=None)
        rounds_log.append({
            "round": rnd, "n_proposed": len(round_cands),
            "n_valid": sum(1 for c in round_cands if c.get("valid")),
            "n_front": len(round_front), "archive_front_size": len(archive_front),
            "new_to_archive": added,
            "guidance": {k: guidance[k] for k in ("prefer_families", "avoid_families", "promising_pairs", "notes")},
            "candidates": [_cand_brief(c) for c in round_cands],
            "best_net_sharpe": (best or {}).get("objectives", {}).get("net_sharpe"),
        })
        # 前沿是否推进：归档前沿变大 或 最优 reward 提高 → 视为本轮把前沿推进了
        cur_best = max((c["objectives"]["net_sharpe"] for c in archive_front), default=-1e9)
        progressed = (len(archive_front) > prev_front_size) or (cur_best > best_frontier + 1e-6)
        prev_front_size = len(archive_front)
        best_frontier = max(best_frontier, cur_best)
        no_improve = 0 if progressed else no_improve + 1
        events.emit("result", f"第 {rnd} 轮完成", phase="组合构建·GRPO", level="good",
                    detail=guidance["notes"],
                    metrics={"本轮候选": len(round_cands), "前沿": len(round_front),
                             "归档前沿": len(archive_front), "前沿最优净Sharpe": round(best_frontier, 3) if best_frontier > -1e8 else None,
                             "无推进轮数": no_improve})
        if no_improve >= patience:
            events.emit("info", f"前沿连续 {patience} 轮未推进，提前停止（共 {rnd + 1} 轮）", phase="组合构建·GRPO")
            break
        if cid >= max_candidates:
            events.emit("info", f"达候选预算 {max_candidates}，停止（共 {rnd + 1} 轮）", phase="组合构建·GRPO")
            break

    # 封闭段：对归档 Pareto 前沿各评估一次（M-5，holdout 仅此一次）
    final_front_idx = [i for i, r in enumerate(non_dominated_sort([c["objectives"] for c in archive], reward_keys)) if r == 0] if archive else []
    pareto_front = [archive[i] for i in final_front_idx]
    pareto_front.sort(key=lambda c: c["objectives"]["net_sharpe"], reverse=True)
    sealed_eval = []
    hwork = holdout.copy()

    def _do_sealed_front_eval() -> list[dict]:
        rows = []
        for c in pareto_front:
            cols = [f + "_z" for f in c["factors"] if (f + "_z") in hwork.columns]
            signs = {f + "_z": (c.get("signs") or {}).get(f, registry.spec(f).default_direction)
                     for f in c["factors"] if (f + "_z") in hwork.columns}
            coeffs = {f + "_z": float((c.get("coeffs") or {}).get(f, 1.0)) for f in c["factors"] if (f + "_z") in hwork.columns}
            sic = None
            if len(cols) >= 2:
                try:
                    hwork["__combo"] = _compose(hwork, cols, signs, c.get("op", "linear"), coeffs)   # 同 research 的合成口径
                    sic = window_ic(hwork, "__combo", windows.sealed, rb, rs)
                except Exception:  # noqa: BLE001
                    sic = None
            c["sealed_ic"] = None if sic is None else round(float(sic), 5)
            rows.append({"id": c["id"], "factors": c["factors"], "sealed_ic": c["sealed_ic"]})
        return rows

    if ledger is not None and gate is not None:
        # 护栏路径：封闭段评估经一次性账本 + 能力令牌强制，二次评估抛 SealedViolation。
        from alphaforge.kernel.guardrails.protocol import panel_fingerprint
        from alphaforge.kernel.guardrails.sealed_once import ledger_key, sealed_eval_once

        fp = panel_fingerprint(holdout)
        gate.require(gate.issue("sealed_eval", fp, windows.sealed), "sealed_eval", fp)
        card_set_hash = content_hash_combo([c["id"] for c in pareto_front])
        key = ledger_key(fp, windows.sealed, card_set_hash)
        events.emit("gate", "封闭段开启（前沿评估，仅一次）", phase="组合构建·GRPO", level="good",
                    method="sealed_eval_once",
                    detail="GRPO 归档 Pareto 前沿在 holdout 封闭段经一次性账本与能力令牌评估一次。",
                    metrics={"前沿组合数": len(pareto_front), "封闭键": key[:12]})
        sealed_eval = sealed_eval_once(ledger, key, {"n_front": len(pareto_front),
                                                     "sealed_window": list(windows.sealed)}, _do_sealed_front_eval)
    else:
        sealed_eval = _do_sealed_front_eval()

    # 回归显著性分析（用户要求）：对【每个】前沿组合在全样本上做 Newey-West HAC + Fama-MacBeth（与单因子同口径），
    # 并把显著性纳入筛选 —— 显著者(NW RankIC 与 FM 都过 5%)优先排序、打 significant 标记。
    from alphaforge.core.backtest.significance import factor_significance
    swork = panel.copy()
    for c in pareto_front:
        cols = [f + "_z" for f in c["factors"] if (f + "_z") in swork.columns]
        if len(cols) < 2:
            continue
        signs = {f + "_z": (c.get("signs") or {}).get(f, registry.spec(f).default_direction) for f in c["factors"] if (f + "_z") in swork.columns}
        coeffs = {f + "_z": float((c.get("coeffs") or {}).get(f, 1.0)) for f in c["factors"] if (f + "_z") in swork.columns}
        try:
            swork["__combo"] = _compose(swork, cols, signs, c.get("op", "linear"), coeffs)
            fwd = combine._forward_ret_frame(swork, rb, rs)
            fbuy = swork.loc[swork["minute"].eq(rb), ["trade_date", "symbol", "__combo"]].drop_duplicates(["trade_date", "symbol"])
            merged = fbuy.merge(fwd, on=["trade_date", "symbol"], how="inner")
            merged = merged[merged["buy_ok"].fillna(False)].rename(columns={"__combo": "f", "fwd_ret": "r"})
            sig = factor_significance(merged, "f", "r", rb, rs)
            c["significance"] = sig
            c["significant"] = (sig.get("level") == "good")          # 两项都过 5%
            c["sig_level"] = sig.get("level")                         # good/warn/bad
        except Exception as e:  # noqa: BLE001
            log.warning("组合显著性失败 %s：%s", c.get("id"), e)
            c["significant"] = None
    # 显著性纳入筛选：显著(2项过) > 弱显著(1项过) > 不显著；同级再按净 Sharpe
    _sig_rank = {"good": 2, "warn": 1, "bad": 0, None: 0}
    pareto_front.sort(key=lambda c: (_sig_rank.get(c.get("sig_level")), c["objectives"]["net_sharpe"]), reverse=True)
    n_sig = sum(1 for c in pareto_front if c.get("significant"))

    # 空前沿诊断：评估了候选却无一通过有效性，多因数据交易日不足（组合需研究段 ≥15 日且样本外 IC 可算）。
    # 给出明确诊断而非裸空态；不放宽门控（诚实：是门控正确剔除，非搜索失败）。
    diagnostic = None
    if not pareto_front:
        wd = windows.as_dict()
        tds = pd.Index(pd.Series(panel["trade_date"].unique()).sort_values())

        def _cnt(rng):
            return int(((tds >= rng[0]) & (tds <= rng[1])).sum()) if rng and len(rng) == 2 else 0
        n_train, n_val, n_sealed = _cnt(wd.get("train")), _cnt(wd.get("val")), _cnt(wd.get("sealed"))
        diagnostic = {
            "n_candidates_evaluated": cid, "n_valid": 0,
            "train_days": n_train, "val_days": n_val, "sealed_days": n_sealed, "min_required_days": 15,
            "reason": (f"评估了 {cid} 个组合候选，但无一通过有效性校验。最可能原因是数据交易日不足："
                       f"组合须研究段回测 ≥15 个交易日且样本外 IC 可估计（≥4 折），当前研究段约 {n_train} 个交易日、"
                       f"样本外 {n_val}+{n_sealed} 个交易日，窗口过短——回撤/Sharpe 不可信、样本外 IC 无法计算，"
                       "全部候选被有效性门控正确剔除（非搜索失败，且不放宽门控）。请改用交易日更充足的区间"
                       "（建议研究段 ≥约 40 个交易日）后重跑；单因子排名不受此门控影响，仍可参考。"),
        }

    events.emit("gate", "GRPO 组合搜索完成", phase="组合构建·GRPO", level="good",
                detail=f"Pareto 前沿 {len(pareto_front)} 个组合（显著 {n_sig} 个）；封闭段各评一次，每个组合均做 NW+Fama-MacBeth",
                metrics={"前沿大小": len(pareto_front), "显著组合数": n_sig, "归档总数": len(archive),
                         "最优净Sharpe": (pareto_front[0]["objectives"]["net_sharpe"] if pareto_front else None)},
                artifact={"type": "factor_combo", "ref": "factor_combo"})

    return {
        "method": "grpo_nsga2_group_search",
        "objectives": list(OBJ_KEYS), "objective_labels": OBJ_LABEL,
        "windows": windows.as_dict(),
        "pool_size": len(seeds), "seeds_top": seeds[:10],
        "config": {"max_rounds": max_rounds, "rounds_run": len(rounds_log), "per_lens": per_lens, "n_lenses": len(lenses),
                   "search_mode": search_mode, "reward_mode": reward_mode, "reward_keys": list(reward_keys),
                   "patience": patience, "max_candidates": max_candidates,
                   "mcts_c_puct": mcts_c_puct, "mcts_max_combo": mcts_max_combo,
                   "used_llm": bool(use_llm), "model": model if use_llm else "",
                   "buy_time": rb, "sell_time": rs},
        "rounds": rounds_log,
        "pareto_front": [_cand_full(c) for c in pareto_front],
        "archive_size": len(archive),
        "sealed_eval": sealed_eval,
        "n_candidates_total": cid,
        "diagnostic": diagnostic,
        "caveat": "全程仅在 research 打分；holdout 物理隔离、封闭段对前沿各评一次。成本/换手为假设，须敏感性核对。",
    }


def content_hash_combo(card_ids: list[str]) -> str:
    """对前沿组合集合取稳定内容哈希（sealed-once 账本键的卡片集字段）。"""
    from alphaforge.core.utils import content_hash
    return content_hash("group_search_front", sorted(str(x) for x in card_ids))


def _cand_brief(c: dict) -> dict:
    return {"id": c.get("id"), "factors": c["factors"], "lens": c.get("lens"), "valid": c.get("valid"),
            "rank": c.get("rank"), "advantage": c.get("advantage"),
            "net_oos_ic": (c.get("metrics") or {}).get("net_oos_ic"),
            "net_sharpe": (c.get("metrics") or {}).get("net_sharpe")}


def _cand_full(c: dict) -> dict:
    return {"id": c.get("id"), "factors": c["factors"], "scheme": c.get("scheme"), "lens": c.get("lens"),
            "op": c.get("op", "linear"), "signs": c.get("signs") or {}, "coeffs": c.get("coeffs") or {},
            "rationale": c.get("rationale"), "origin": c.get("origin"),
            "rank": c.get("rank"), "advantage": c.get("advantage"), "crowding": c.get("crowding"),
            "objectives": {k: round(c["objectives"][k], 5) for k in OBJ_KEYS},
            "metrics": c.get("metrics"), "sealed_ic": c.get("sealed_ic"),
            "significance": c.get("significance"), "significant": c.get("significant"), "sig_level": c.get("sig_level"),
            "critique": {"survives": (c.get("critique") or {}).get("survives"),
                         "verdict": (c.get("critique") or {}).get("verdict")}}
