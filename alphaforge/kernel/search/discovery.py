"""LLM 因子发现循环（参考 LBG-Agent 的密封评估协议）。

每个 trial：
  1. Editor（LLM/离线）提出一个带【可证伪假设 + 预期 IC 方向】的结构化因子（DSL）。
  2. 不变式校验（机械）：DSL 可求值、产出有限非常量、与已接受卡片非高度重复。
  3. 在 train/val 上评估 RankIC；ValidationGate 由分类信号决定接受/拒绝。
  4. Reflector（规则/LLM）记录归因，更新记忆，但【不能推翻机械判定】（抗谄媚）。
所有 trial 结束后，封闭测试段仅开启一次，对已接受卡片各评估一次，统计封闭验证数（主指标）。
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass

import numpy as np
import pandas as pd

from alphaforge.config import AgentConfig
from alphaforge.core.factors import dsl
from alphaforge.core.factors.normalize import standardize_cross_section
from alphaforge.core.factors.registry import FactorRegistry
from alphaforge.core.governance.sealed import Windows, slice_panel, split_windows, window_ic
from alphaforge.core.utils import get_logger
from alphaforge.kernel import io as events
from alphaforge.kernel import llm
from alphaforge.kernel.memory.alpha_cards import AlphaCard, AlphaCardLibrary
from alphaforge.kernel.search.prescreen import _max_abs_corr
from alphaforge.kernel.subagents import proposer

log = get_logger("alphaforge.kernel.search.discovery")

EDITOR_SYSTEM = (
    "你是 A 股分钟线因子研究员（编辑器角色）。核心 alpha 仅来自分钟 OHLCV、量、额及其派生量。"
    "严禁未来函数（只用 trailing 信息）。受 T+1 约束，预测目标为次日同一时点收益。"
    "你只输出 JSON 数组，不写任何解释性散文。"
)


@dataclass
class DiscoveryConfig:
    n_trials: int = 8
    candidates_per_call: int = 4
    ic_threshold: float = 0.015   # 顾问 I-3：略提阈值；配合先验方向与 train/val 一致性，使密封检验可证伪
    dedup_corr: float = 0.95
    train_frac: float = 0.6
    val_frac: float = 0.2
    buy_time: str = "10:00"
    sell_time: str = "14:45"
    max_ensemble: int = 6        # 组合器最多纳入的因子数


def _editor_prompt(seeds: list[dict], memory: dict, n: int) -> str:
    seed_txt = "\n".join(f"- {s['factor_id']}: train_ic={s.get('train_ic')}" for s in seeds[:6])
    tried = ", ".join(memory.get("tried_ids", [])[-12:])
    notes = "；".join(memory.get("notes", [])[-4:])
    return (
        f"已有较强基因子（仅供启发，可改进或跨类组合）：\n{seed_txt}\n"
        f"已尝试过的候选 id（勿重复）：{tried or '（无）'}\n"
        f"近期归因笔记：{notes or '（无）'}\n\n"
        f"请提出 {n} 个【新】分钟线因子候选，每个含可证伪假设与预期 RankIC 方向。\n"
        "DSL 语法（严格遵守，窗口用具体整数，不要留 W）：\n"
        '  基信号字符串："ret_20" "vol_20" "amt_surge_20" "path_eff_20" "close_adj" "amount" "volume" "log_ret" "close_pos"\n'
        '  一元：{"op":"neg","arg":<spec>}（也支持 abs/sign）\n'
        '  二元：{"op":"div","args":[<spec>,<spec>]}（也支持 add/sub/mul）\n'
        '  滚动：{"op":"roll","arg":<spec>,"window":20,"agg":"mean"}（agg: mean/std/sum/skew）\n'
        '  横截面：{"op":"rank_cs","arg":<spec>} 或 {"op":"zscore_cs","arg":<spec>}\n\n'
        "输出 JSON 数组，每项："
        '{"candidate_id":"snake_case_id","dsl_spec":<spec>,"expected_sign":1或-1,'
        '"hypothesis":"一句可证伪假设","mechanism":"经济机制"}'
    )


def _llm_editor(seeds, memory, cfg: DiscoveryConfig, agent_cfg: AgentConfig) -> list[dict]:
    text = llm.complete(_editor_prompt(seeds, memory, cfg.candidates_per_call), EDITOR_SYSTEM,
                        agent_cfg.provider, agent_cfg.model)
    out = []
    for s in llm.parse_specs(text or ""):
        if not isinstance(s, dict) or "dsl_spec" not in s:
            continue
        try:
            formula = dsl.describe(s["dsl_spec"])
        except Exception:  # noqa: BLE001
            continue
        out.append({
            "candidate_id": s.get("candidate_id", f"llm_{len(out)}"),
            "dsl_spec": s["dsl_spec"], "formula": formula,
            "expected_sign": int(s.get("expected_sign", 1)) if s.get("expected_sign") in (1, -1, "1", "-1") else 1,
            "hypothesis": s.get("hypothesis", ""), "mechanism": s.get("mechanism", ""),
            "origin": "llm_variant", "base": "", "category": "llm",
        })
    return out


def _offline_editor(seeds, registry, cfg: DiscoveryConfig, used: set) -> list[dict]:
    """离线编辑器：跨不同基因子轮询取变体，保证候选多样性（否则组合无增量）。

    expected_sign 取自该基因子训练段 IC 的符号（train 可见，合法的先验）。
    """
    pool = seeds[:8]
    variants = {s["factor_id"]: proposer._offline_variants(registry.spec(s["factor_id"]), 6) for s in pool}
    # 预期方向来自因子的【经济先验 default_direction】，绝不从 train_ic 反推（否则密封检验恒真，顾问 I-3）
    signs = {s["factor_id"]: registry.spec(s["factor_id"]).default_direction for s in pool}
    out: list[dict] = []
    seen = set(used)
    depth = 0
    while len(out) < cfg.candidates_per_call and depth < 6:
        progressed = False
        for s in pool:  # 每轮先从每个不同基因子各取一个变体 -> 多样性优先
            vs = variants.get(s["factor_id"], [])
            if depth < len(vs):
                v = vs[depth]
                if v["candidate_id"] not in seen:
                    seen.add(v["candidate_id"])
                    out.append({**v, "expected_sign": signs[s["factor_id"]],
                                "hypothesis": f"{v['mechanism']}（经济先验方向取自基因子 {s['factor_id']} 的 default_direction）"})
                    progressed = True
                    if len(out) >= cfg.candidates_per_call:
                        return out
        depth += 1
        if not progressed:
            break
    return out


def run_discovery(panel: pd.DataFrame, registry: FactorRegistry, agent_cfg: AgentConfig,
                  cfg: DiscoveryConfig, library_path: str, run_id: str | None = None, counter=None,
                  ledger=None, gate=None) -> dict:
    """密封发现循环。``ledger``（SealedOnceLedger）与 ``gate``（KernelGate）可选：

    二者同时给出时，最终封闭段（physical_split 后在 holdout 上对已接受卡片各评一次）经
    ``sealed_eval_once`` 包裹，键 = content_hash(panel_fingerprint(holdout), windows.sealed, card_set_hash)，
    并要求一枚 ``sealed_eval`` 能力令牌；二次封闭评估抛 SealedViolation，"封闭段仅评一次"由结构强制。
    为 None 时保持原内存控制流（``if card.sealed_ic is not None: continue`` 的隐式一次性，向后兼容）。
    """
    from alphaforge.core.governance.protocol import physical_split

    panel = panel.copy()
    windows = split_windows(panel, cfg.train_frac, cfg.val_frac)
    # holdout 物理隔离（M-5）：发现循环只持有 research，sealed 段在内存中就不可见。
    research, holdout = physical_split(panel, windows.sealed[0])
    base_cols = [fid + "_z" for fid in registry.ids() if (fid + "_z") in research.columns]

    # 基因子在 train 上打分，作为种子（只用 research 的 train 段，sealed 永不接触）
    seeds = []
    for fid in registry.ids():
        col = fid + "_z" if (fid + "_z") in research.columns else fid
        if col not in research.columns:
            continue
        tic = window_ic(research, col, windows.train, cfg.buy_time, cfg.sell_time)
        if tic is not None:
            seeds.append({"factor_id": fid, "col": col, "train_ic": round(tic, 5)})
    seeds.sort(key=lambda s: abs(s["train_ic"]), reverse=True)
    events.emit("think", "选择种子因子", phase="因子发现",
                thinking="按训练段 |IC| 排序选最强基因子作启发，编辑器在此基础上提出全新（可跨类）因子；sealed 段永不参与选择。",
                detail="；".join(f"{s['factor_id']}(train_ic={s['train_ic']})" for s in seeds[:5]))

    lib = AlphaCardLibrary(library_path)
    accepted_cols: list[str] = []
    memory = {"tried_ids": [], "notes": [], "accepted": [], "rejected": []}
    trials = []
    use_llm = llm.available(agent_cfg.provider)
    llm_attempted = use_llm
    used_ids: set = set()
    now = _dt.datetime.now().isoformat(timespec="seconds")

    while len(trials) < cfg.n_trials:
        if use_llm:
            batch = _llm_editor(seeds, memory, cfg, agent_cfg)
            if not batch:  # LLM 无有效输出 -> 降级离线模板，保证发现循环不中断
                log.warning("LLM 编辑器无有效输出，降级为离线确定性模板")
                events.emit("warn", "发现循环降级为离线模板", phase="因子发现", level="warn",
                            detail="LLM 编辑器无有效输出，后续候选来自离线确定性模板（变体排列，非新颖发现）")
                use_llm = False
                batch = _offline_editor(seeds, registry, cfg, used_ids)
        else:
            batch = _offline_editor(seeds, registry, cfg, used_ids)
        if not batch:
            break
        editor_name = "claude -p 编辑器" if use_llm else "离线确定性编辑器"
        events.emit("tool", f"{editor_name} 提出候选", phase="因子发现", method=editor_name,
                    thinking="每个候选自带可证伪假设与预期 IC 方向（先验），便于门控按符号验证、抗谄媚。",
                    metrics={"本批候选数": len(batch)})
        progressed = False
        for cand in batch:
            if len(trials) >= cfg.n_trials:
                break
            cid = cand["candidate_id"]
            if cid in used_ids:
                continue
            used_ids.add(cid)
            memory["tried_ids"].append(cid)
            progressed = True
            if counter is not None:
                counter.add("discovery", 1)   # 实际执行的发现试验计数（M-5）
            trial = _run_trial(research, cand, windows, cfg, accepted_cols, lib, now, agent_cfg.provider)
            trials.append(trial["log"])
            card = trial["card"]
            glog = trial["log"]["gate"]
            events.emit("think", f"候选 {cid}", phase="因子发现", method=card.formula or cid,
                        thinking=(f"假设：{card.hypothesis or '（无）'}（预期方向 {card.expected_sign:+d}；"
                                  f"机制：{card.mechanism or '—'}）"))
            accepted = card.status == "accepted"
            events.emit("gate", ("接受" if accepted else "拒绝") + f"候选 {cid}", phase="因子发现",
                        level="good" if accepted else "warn",
                        detail=glog.get("reason", "") or "通过五项机械门控",
                        metrics={"train_ic": card.train_ic, "val_ic": card.val_ic,
                                 "方向符合先验": glog.get("sign_matches"), "非重复": glog.get("not_duplicate")})
            if accepted:
                accepted_cols.append(trial["zcol"])
                memory["accepted"].append(cid)
                memory["notes"].append(f"接受 {cid}: val_ic={card.val_ic}")
            else:
                memory["rejected"].append(cid)
                memory["notes"].append(f"拒绝 {cid}: {glog.get('reason','')}")
        if not progressed:
            break

    # 封闭测试：仅开一次，对已接受卡片各评估一次
    events.emit("tool", "封闭测试（仅开启一次）", phase="因子发现", method="sealed evaluation",
                thinking="所有 trial 结束，开启此前从未触碰的封闭测试段，对已接受卡片各评估一次——这是抗过拟合的主指标。",
                metrics={"待测卡片数": len(lib.accepted())})

    def _do_sealed_eval() -> list[dict]:
        rows = []
        for card in lib.accepted():
            if card.sealed_ic is not None:
                continue
            zcol = f"disc__{card.card_id}_z"
            if zcol not in holdout.columns:   # 仅在此刻、仅在 holdout 上求值（封闭段首次也是唯一一次开启）
                try:
                    holdout[zcol] = standardize_cross_section(holdout.assign(_v=dsl.evaluate(card.dsl_spec, holdout)), "_v")
                except Exception:  # noqa: BLE001
                    continue
            sic = window_ic(holdout, zcol, windows.sealed, cfg.buy_time, cfg.sell_time)
            card.sealed_ic = None if sic is None else round(sic, 5)
            ok = (sic is not None and abs(sic) >= cfg.ic_threshold and np.sign(sic) == card.expected_sign)
            card.status = "sealed_validated" if ok else "sealed_failed"
            rows.append({"card_id": card.card_id, "sealed_ic": card.sealed_ic, "status": card.status})
        return rows

    if ledger is not None and gate is not None:
        # 护栏路径：封闭段评估经一次性账本 + 能力令牌强制，二次评估抛 SealedViolation。
        from alphaforge.kernel.guardrails.protocol import panel_fingerprint
        from alphaforge.kernel.guardrails.sealed_once import ledger_key, sealed_eval_once
        from alphaforge.core.utils import content_hash

        fp = panel_fingerprint(holdout)
        gate.require(gate.issue("sealed_eval", fp, windows.sealed), "sealed_eval", fp)
        card_set_hash = content_hash("discovery_cards", sorted(c.card_id for c in lib.accepted()))
        key = ledger_key(fp, windows.sealed, card_set_hash)
        events.emit("gate", "封闭段开启（仅一次）", phase="因子发现", level="good", method="sealed_eval_once",
                    detail="已接受卡片在 holdout 封闭段经一次性账本与能力令牌评估一次。",
                    metrics={"待测卡片数": len(lib.accepted()), "封闭键": key[:12]})
        sealed_results = sealed_eval_once(ledger, key, {"n_accepted": len(lib.accepted()),
                                                       "sealed_window": list(windows.sealed)}, _do_sealed_eval)
    else:
        sealed_results = _do_sealed_eval()

    events.emit("result", "封闭测试完成", phase="因子发现",
                level="good" if lib.sealed_validated() else "warn",
                metrics={"封闭验证通过数": len(lib.sealed_validated()), "接受卡片数": len(lib.accepted())})

    # 多因子组合（Combiner）：在 research 上贪心前向选择，组合在 holdout 密封段只评估一次
    ensemble = _build_ensemble(research, holdout, lib, windows, cfg)
    if ensemble:
        events.emit("result", "多因子组合完成", phase="因子发现", method="贪心前向选择", level="good",
                    thinking="每步纳入对验证段 IC 边际增量最大、且与已选低相关（去冗余）的因子，方向归一等权合成；组合密封段只评估一次。",
                    metrics={"成分因子数": ensemble.get("n_factors"), "组合密封 IC": ensemble.get("sealed_ic"),
                             "超过最佳单因子": ensemble.get("beats_best_single")})
    else:
        events.emit("info", "未形成多因子组合", phase="因子发现",
                    detail="有正增量的组合不足两个因子，最优为单因子。")

    # 对抗 critic（B-2）：对最强封闭卡片与组合做对抗检验（机械为准，LLM 红队附加意见）
    critique = _critique_discovery(lib, ensemble, agent_cfg, use_llm)
    if critique:
        events.emit("gate", ("对抗 critic：存活" if critique.get("survives") else "对抗 critic：被否决"),
                    phase="因子发现", level="good" if critique.get("survives") else "warn",
                    method="adversarial critic",
                    thinking="红队尽力反驳：成本是否吃掉 alpha、样本外是否翻转、封闭是否复现、换手/集中度是否脆弱。",
                    detail=critique.get("verdict", ""),
                    metrics={"稳健度": critique.get("score"), "严重反驳": critique.get("n_high")})
    lib.save()

    # M-6：把本 run 已接受卡片并入跨 run alpha 资产库（记录血缘；机械门控与人工标注分离）
    store_summary = None
    try:
        from alphaforge.kernel.memory.alpha_store import AlphaStore

        store = AlphaStore()
        store.ingest_library(lib, run_id or "unknown_run")
        store.save()
        store_summary = store.summary()
        events.emit("result", "并入跨 run alpha 资产库", phase="因子发现", method="AlphaStore",
                    thinking="同一 DSL 因子跨 run 合并为一条资产并追加血缘；人工标注与机械门控物理隔离。",
                    metrics={"资产总数": store_summary.get("n_assets"),
                             "封闭验证资产": store_summary.get("n_sealed_validated"),
                             "多 run 复现": store_summary.get("n_multi_run")})
    except Exception as e:  # noqa: BLE001
        log.warning("写入跨 run alpha 资产库失败：%s", e)

    best_single_sealed = max((abs(c.sealed_ic) for c in lib.accepted() if c.sealed_ic is not None), default=None)
    return {
        "provider": agent_cfg.provider, "used_llm": llm_attempted, "downgraded_to_offline": llm_attempted and not use_llm,
        "windows": windows.as_dict(),
        "config": {"n_trials": cfg.n_trials, "ic_threshold": cfg.ic_threshold,
                   "eval_combo": {"buy_time": cfg.buy_time, "sell_time": cfg.sell_time}, "max_ensemble": cfg.max_ensemble},
        "seeds_top": seeds[:8],
        "physical_isolation": {"research_range": [windows.train[0], windows.val[1]],
                               "holdout_range": list(windows.sealed),
                               "note": "holdout 物理切出，发现循环不可见；封闭段在 holdout 上仅评估一次（M-5）。"},
        "trials": trials,
        "alpha_cards": lib.to_records(),
        "alpha_store": store_summary,
        "critique": critique,
        "sealed_results": sealed_results,
        "ensemble": ensemble,
        "summary": {**lib.summary(), "n_trials": len(trials),
                    "n_accepted": len(lib.accepted()),
                    "primary_metric_sealed_validated": len(lib.sealed_validated()),
                    "best_single_sealed_abs_ic": None if best_single_sealed is None else round(best_single_sealed, 5),
                    "ensemble_sealed_ic": (ensemble or {}).get("sealed_ic"),
                    "ensemble_beats_best_single": (ensemble or {}).get("beats_best_single")},
        "memory": memory,
        "caveat": "单因子与组合的封闭测试段均仅开启一次，LLM 永不接触；设计文档无实测值，以下为真实分钟数据复现结果。",
    }


def _build_ensemble(research: pd.DataFrame, holdout: pd.DataFrame, lib: AlphaCardLibrary,
                    windows: Windows, cfg: DiscoveryConfig) -> dict | None:
    """在 research 上贪心前向选择多因子组合（仅用 train/val 选择），最终在 holdout 密封段只评估一次。

    每步纳入对当前组合【验证段 RankIC】边际增量最大的卡（方向归一等权合成），不再提升即停。
    选择只看 research；holdout 仅在最后合成组合时开启一次（M-5 物理隔离）。
    """
    from alphaforge.kernel.runtime.combine import combine_equal_z

    cards = lib.accepted()
    col_card: dict[str, AlphaCard] = {}
    for c in cards:
        col = f"disc__{c.card_id}_z"
        if col not in research.columns:
            try:
                research[col] = standardize_cross_section(research.assign(_v=dsl.evaluate(c.dsl_spec, research)), "_v")
            except Exception:  # noqa: BLE001
                continue
        col_card[col] = c
    cols = list(col_card)
    if len(cols) < 2:
        return None  # 至少两个因子才谈得上组合
    directions = {col: col_card[col].expected_sign for col in cols}

    # 因子两两相关（去冗余守卫：不纳入与已选高度相关的因子）——只看 research
    corr = research[cols].corr().abs()

    selected: list[str] = []
    best_abs = 0.0
    trajectory = []
    remaining = list(cols)
    while remaining and len(selected) < cfg.max_ensemble:
        scored = []
        for c in remaining:
            if selected and corr.loc[c, selected].max() > 0.9:  # 与已选高度相关 -> 跳过（冗余）
                continue
            research["__ens_tmp"] = combine_equal_z(research, selected + [c], directions)
            ic = window_ic(research, "__ens_tmp", windows.val, cfg.buy_time, cfg.sell_time)
            scored.append((c, ic if ic is not None else 0.0))
        if not scored:
            break
        c_best, ic_best = max(scored, key=lambda x: abs(x[1]))
        if abs(ic_best) <= best_abs + 1e-4:  # 无边际提升即停
            break
        selected.append(c_best)
        remaining.remove(c_best)
        best_abs = abs(ic_best)
        trajectory.append({"added_card": col_card[c_best].card_id, "n_factors": len(selected), "val_ic": round(ic_best, 5)})
    if len(selected) < 2:
        return None

    research["__ens_final"] = combine_equal_z(research, selected, directions)
    val_ic = window_ic(research, "__ens_final", windows.val, cfg.buy_time, cfg.sell_time)
    train_ic = window_ic(research, "__ens_final", windows.train, cfg.buy_time, cfg.sell_time)
    # 各成分边际贡献（验证段留一）
    constituents = []
    for c in selected:
        sub = [x for x in selected if x != c]
        if sub:
            research["__loo"] = combine_equal_z(research, sub, directions)
            loo = window_ic(research, "__loo", windows.val, cfg.buy_time, cfg.sell_time)
        else:
            loo = None
        marg = None if (val_ic is None or loo is None) else round(abs(val_ic) - abs(loo), 5)
        constituents.append({"card_id": col_card[c].card_id, "formula": col_card[c].formula,
                             "expected_sign": col_card[c].expected_sign, "marginal_val_ic": marg})

    # 密封段：在 holdout 上重算成分列并合成组合，仅评估一次
    for c in selected:
        if c not in holdout.columns:
            try:
                holdout[c] = standardize_cross_section(holdout.assign(_v=dsl.evaluate(col_card[c].dsl_spec, holdout)), "_v")
            except Exception:  # noqa: BLE001
                return None
    holdout["__ens_final"] = combine_equal_z(holdout, selected, directions)
    sealed_ic = window_ic(holdout, "__ens_final", windows.sealed, cfg.buy_time, cfg.sell_time)
    best_single = max((abs(col_card[c].sealed_ic) for c in selected if col_card[c].sealed_ic is not None), default=None)
    status = ("ensemble_sealed_validated"
              if (sealed_ic is not None and abs(sealed_ic) >= cfg.ic_threshold) else "ensemble_sealed_failed")
    return {
        "method": "greedy_forward_val_ic",
        "n_factors": len(selected),
        "constituents": constituents,
        "selection_trajectory": trajectory,
        "train_ic": None if train_ic is None else round(train_ic, 5),
        "val_ic": None if val_ic is None else round(val_ic, 5),
        "sealed_ic": None if sealed_ic is None else round(sealed_ic, 5),
        "status": status,
        "best_single_sealed_abs_ic": None if best_single is None else round(best_single, 5),
        "beats_best_single": None if (sealed_ic is None or best_single is None) else bool(abs(sealed_ic) > best_single),
    }


def _run_trial(panel, cand, windows: Windows, cfg: DiscoveryConfig, accepted_cols, lib: AlphaCardLibrary,
               created: str, provider: str) -> dict:
    cid = cand["candidate_id"]
    zcol = f"disc__{cid}_z"
    gate = {"invariant_pass": False, "not_duplicate": True, "val_significant": False,
            "sign_matches": False, "train_val_consistent": False, "reason": ""}
    train_ic = val_ic = None

    # 不变式：DSL 可求值、非常量
    try:
        raw = pd.to_numeric(dsl.evaluate(cand["dsl_spec"], panel), errors="coerce")
    except Exception as e:  # noqa: BLE001
        gate["reason"] = f"DSL 求值失败: {e}"
        return _finalize(cand, zcol, gate, train_ic, val_ic, lib, created, provider, "rejected")
    finite = raw.replace([np.inf, -np.inf], np.nan).dropna()
    if len(finite) < max(50, 0.05 * len(panel)) or finite.nunique() < 5:
        gate["reason"] = "有效值过少或近似常量"
        return _finalize(cand, zcol, gate, train_ic, val_ic, lib, created, provider, "rejected")
    gate["invariant_pass"] = True
    panel[zcol] = standardize_cross_section(panel.assign(_v=raw), "_v")

    # 去重
    dup = _max_abs_corr(panel[zcol], panel, accepted_cols)
    if dup is not None and dup > cfg.dedup_corr:
        gate["not_duplicate"] = False
        gate["reason"] = f"与已接受卡片高度重复(|corr|={dup:.2f})"
        return _finalize(cand, zcol, gate, train_ic, val_ic, lib, created, provider, "rejected")

    # train / val IC（sealed 不碰）
    train_ic = window_ic(panel, zcol, windows.train, cfg.buy_time, cfg.sell_time)
    val_ic = window_ic(panel, zcol, windows.val, cfg.buy_time, cfg.sell_time)
    exp = cand["expected_sign"]
    if val_ic is not None:
        gate["val_significant"] = abs(val_ic) >= cfg.ic_threshold
        gate["sign_matches"] = bool(np.sign(val_ic) == exp)
    if train_ic is not None and val_ic is not None:
        gate["train_val_consistent"] = bool(np.sign(train_ic) == np.sign(val_ic))

    # 接受 = 不变式 + 非重复 + val 显著 + 方向符合【经济先验】 + train/val 同号（顾问 I-3：恢复为硬门控）
    accept = (gate["invariant_pass"] and gate["not_duplicate"] and gate["val_significant"]
              and gate["sign_matches"] and gate["train_val_consistent"])
    if not accept and not gate["reason"]:
        gate["reason"] = "未过验证门控（val 不显著 / 方向不符先验 / train-val 不一致）"
    return _finalize(cand, zcol, gate, train_ic, val_ic, lib, created, provider,
                     "accepted" if accept else "rejected")


def _critique_discovery(lib: AlphaCardLibrary, ensemble: dict | None, agent_cfg: AgentConfig, use_llm: bool) -> dict | None:
    """对最强封闭卡片与组合做对抗 critic（B-2）。"""
    from alphaforge.kernel.subagents.critic import critique_factor

    provider = agent_cfg.provider if use_llm else "offline"
    accepted = [c for c in lib.accepted() if c.sealed_ic is not None]
    if not accepted and not ensemble:
        return None
    out: dict = {}
    if accepted:
        best = max(accepted, key=lambda c: abs(c.sealed_ic))
        out["best_card"] = {"card_id": best.card_id, **critique_factor({
            "name": best.card_id, "formula": best.formula, "mechanism": best.mechanism,
            "expected_sign": best.expected_sign, "val_ic": best.val_ic,
            "sealed_ic": best.sealed_ic, "sealed_status": best.status,
        }, use_llm=use_llm, provider=provider, model=agent_cfg.model)}
    if ensemble:
        out["ensemble"] = critique_factor({
            "name": "ensemble", "val_ic": ensemble.get("val_ic"), "sealed_ic": ensemble.get("sealed_ic"),
            "sealed_status": "sealed_failed" if "failed" in str(ensemble.get("status", "")) else "sealed_validated",
        }, use_llm=False, provider="offline")
    # 顶层 survives/score 取卡片为准（无卡片则取组合）
    head = out.get("best_card") or out.get("ensemble") or {}
    out["survives"] = head.get("survives")
    out["score"] = head.get("score")
    out["n_high"] = head.get("n_high")
    out["verdict"] = head.get("verdict")
    return out


def _finalize(cand, zcol, gate, train_ic, val_ic, lib, created, provider, status) -> dict:
    card = AlphaCard(
        card_id=cand["candidate_id"], factor_id=cand["candidate_id"], dsl_spec=cand["dsl_spec"],
        formula=cand.get("formula", ""), hypothesis=cand.get("hypothesis", ""),
        mechanism=cand.get("mechanism", ""), expected_sign=int(cand.get("expected_sign", 1)),
        origin=cand.get("origin", "llm_variant"), base=cand.get("base", ""),
        train_ic=None if train_ic is None else round(train_ic, 5),
        val_ic=None if val_ic is None else round(val_ic, 5),
        status=status, gate=gate, provenance={"provider": provider}, created=created,
    )
    lib.add(card)
    return {"card": card, "zcol": zcol,
            "log": {"candidate_id": card.card_id, "formula": card.formula, "hypothesis": card.hypothesis,
                    "mechanism": card.mechanism, "expected_sign": card.expected_sign,
                    "train_ic": card.train_ic, "val_ic": card.val_ic, "status": status, "gate": gate}}
