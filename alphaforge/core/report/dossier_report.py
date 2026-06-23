"""可审计尽调报告（Round 8）：把 R1-R7 的诊断聚合成单一、可复现、引用诚实的尽调报告。

纯只读聚合层：只接收既有产物 dict，零重算、零 holdout、不调 counter、不 import 任何 backtest/agent/sealed/
governance 计算模块。报告不引入任何新结论/新数值，只转引既有数值并把所有 caveat/DATA_GAP/口径/seed 集中到一处。

设计评审定稿要点（铁律守护）：
- 封闭段仅开一次：报告对 holdout 零计算，只转引【既有】sealed_ic（discovery cards + factor_combo combos），
  对未单独封闭测试的 gated 单因子显式标 DATA_GAP，绝不为出报告新开 holdout。
- 头条唯一权威=FDR-NW 硬门控（多重检验校正后唯一统计判决）；scorecard 整体色与 sealed_ic 降级为辅助、各带注脚。
- 证据层级：研究段诊断 < 样本外(oos_walk_forward) < 封闭段一次性核对(sealed_ic)。
- 不出综合分/评级/推荐；"非投资建议"贯穿；措辞用模板常量（确定性渲染，无 LLM，导出字节可复现）。
"""

from __future__ import annotations

_DISCLAIMER = ("本报告为历史描述性诊断的聚合，非对未来收益的预测、非可投资性背书、非投资建议；"
               "所有数值均转引自既有产物，未引入新结论。")

_EVIDENCE_HIERARCHY = "证据层级：研究段诊断（scorecard/归因） < 样本外（oos_walk_forward） < 封闭段一次性核对（sealed_ic，corroboration 非 validation）。"

# 系统级根因局限（已登记，模板常量；非靠抓自由文本自称穷举）。
_SYSTEM_DATA_GAPS = [
    "数据粒度为 15 分钟而非 1 分钟：日内窗口（如 20/60 bar）超过日内约 16 bar 而塌缩，param_neighborhood 邻窗对照失效（待 1 分钟数据）。",
    "缺真实行业/市值与 PIT 成分历史：用 log 成交额/成交量代理 size/liquidity；is_st 为当前近似；统计风险因子(PCA)为数据驱动协动、无经济标签，均非 Barra 式风险中性化。",
    "封闭段(holdout)样本小：仅最后约 44 个交易日；封闭段对各 discovered card/combo 仅一次性评估、未做跨候选 family-wise/FDR 校正；封闭段单因子最大 |IC| 取 max、含选择偏差。",
    "GRPO 组合层未跨候选 FDR 校正（gated_fdr_nw=None，不与单因子 FDR-NW 门控等价）；net_sharpe 是搜索被优化量、非独立证据。",
    "容量曲线=假设冲击模型（系数为文献经验区间、ADV 为乐观上界）；统计风险中性化=压力测试上界非充分判据；衰减/regime=历史时点依赖诊断非预测。",
    "候选对比中 capacity/PCA/decay/regime/crowding 仅对自动选中的 top 因子评估，不对每个候选评估（评分卡判灰、DATA_GAP）。",
    "选中的 gated 单因子未单独做封闭段评估（本 run 封闭段已用尽、不得为出报告再开）；gated 集合与 sealed 集合可能不重叠。",
]


def _is_ok(x) -> bool:
    return isinstance(x, dict) and not x.get("error")


def _g(d, *keys, default=None):
    cur = d
    for k in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
    return default if cur is None else cur


def _collect_caveats(named: dict) -> list[dict]:
    """机械遍历各产物，收集 caveat 类字段（disclaimer/caveat/*_caveat/note/segment_note/ranking_rule/
    aggregation_rule/reason），去重、标来源 runs/<id>/<artifact>.json#field。不引入新措辞、不静默丢弃。"""
    keys = {"disclaimer", "caveat", "combo_caveat", "note", "segment_note", "ranking_rule",
            "aggregation_rule", "reason", "cost_caveat"}
    out, seen = [], set()

    def walk(obj, artifact, path):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, str) and k in keys and v.strip():
                    sig = v.strip()
                    if sig not in seen:
                        seen.add(sig)
                        out.append({"text": sig, "source": f"{artifact}#{path}{k}"})
                else:
                    walk(v, artifact, f"{path}{k}.")
        elif isinstance(obj, list):
            for i, it in enumerate(obj[:50]):   # 防极端膨胀
                walk(it, artifact, f"{path}{i}.")

    for artifact, obj in named.items():
        if isinstance(obj, dict):
            walk(obj, artifact, "")
    return out


def build_dossier(run_id: str, manifest: dict, data_quality: dict, governance: dict, significance: dict,
                  alpha_beta: dict, scorecard: dict, candidate_comparison: dict,
                  factor_combo: dict, discovery: dict) -> dict:
    """聚合既有产物为单一尽调报告（纯只读、零重算、不碰 holdout、不调 counter）。"""
    named = {"manifest": manifest, "data_quality": data_quality, "governance": governance,
             "significance": significance, "alpha_beta": alpha_beta, "scorecard": scorecard,
             "candidate_comparison": candidate_comparison, "factor_combo": factor_combo, "discovery": discovery}

    sources: list[dict] = []

    def cite(artifact: str, json_path: str):
        sources.append({"artifact": artifact, "json_path": json_path})
        return {"artifact": artifact, "json_path": json_path}

    sc = scorecard if _is_ok(scorecard) else {}
    gov = governance if _is_ok(governance) else {}
    ab = alpha_beta if _is_ok(alpha_beta) else {}
    cc = candidate_comparison if _is_ok(candidate_comparison) else {}
    mf = manifest if _is_ok(manifest) else {}

    gated = gov.get("gated_top_factors") or []
    top_fid = sc.get("factor") or (gated[0] if gated else None)
    top_gated = bool(gated and top_fid in gated)

    # ① 摘要：头条=FDR-NW；overall_color/sealed_ic 辅助、各带注脚就地
    summary = {
        "factor_under_review": top_fid,
        "headline_authority": "FDR-NW 硬门控（多重检验校正后的唯一统计判决力判据）",
        "fdr_nw_gated": top_gated, "n_gated_factors": len(gated),
        "auxiliary_scorecard_overall_color": sc.get("overall_color"),
        "auxiliary_scorecard_note": _g(sc, "aggregation_rule", default="历史描述性保守聚合诊断") + "；非可投资性背书。",
        "auxiliary_sealed_note": "封闭段一次性核对见第⑦节；不参与排序/评分/整体色。",
        "evidence_hierarchy": _EVIDENCE_HIERARCHY,
        "disclaimer": _DISCLAIMER,
        "_cite": [cite("governance", "gated_top_factors"), cite("scorecard", "overall_color")],
    }

    # ② 口径与可复现（roundtrip_bps 的 provenance 锚按实际取值来源条件化，评审 minor）
    _rt_from_sc = sc.get("roundtrip_bps") is not None
    roundtrip_bps = sc.get("roundtrip_bps") if _rt_from_sc else _g(cc, "caliber", "roundtrip_bps")
    _rt_cite = cite("scorecard", "roundtrip_bps") if _rt_from_sc else cite("candidate_comparison", "caliber.roundtrip_bps")
    reproducibility = {
        "caliber_version": mf.get("caliber_version"), "seed": mf.get("seed"),
        "resolution": mf.get("resolution"), "range": mf.get("range"),
        "reference_doc": mf.get("reference_doc"),
        "data_coverage": {k: _g(mf, "data_meta", k) for k in
                          ("minute_days_available", "minute_days_missing", "n_symbols", "n_rows")},
        "missing_dates_sample": _g(mf, "data_meta", "missing_dates_sample", default=[]),
        "roundtrip_bps": roundtrip_bps,
        "cost_caliber_note": "净收益口径；成本为假设（见第⑧节）。roundtrip_bps 取自 scorecard/candidate_comparison 口径头。",
        "open_decisions": mf.get("open_decisions"),
        "_cite": [cite("manifest", "caliber_version/seed/data_meta"), _rt_cite],
    }

    # ③ alpha vs beta
    pa = ab.get("portfolio_attribution") or {}
    icc = ab.get("ic_collapse") or {}
    alpha_beta_sec = {
        "available": bool(pa.get("available")),
        "net_beta": pa.get("net_beta"), "residual_alpha_net": pa.get("residual_alpha_net"),
        "residual_alpha_significant": pa.get("residual_alpha_significant"),
        "beta_explained_var_ratio": pa.get("beta_explained_var_ratio"),
        "pseudo_alpha_suspected": pa.get("pseudo_alpha_suspected"),
        "verdict": pa.get("verdict"), "caveat": pa.get("caveat"),
        "ic_collapse_ratio": icc.get("collapse_ratio"), "ic_collapse_note": icc.get("note"),
        "_cite": [cite("alpha_beta", "portfolio_attribution"), cite("alpha_beta", "ic_collapse")],
    }

    # ④ 风险/容量（假设维，附注脚）
    cap = ab.get("capacity") or {}
    sn = ab.get("statistical_neutralization") or {}
    risk_capacity = {
        "capacity_aum_range": cap.get("capacity_aum_range"),
        "capacity_range_censored": cap.get("capacity_range_censored"),
        "capacity_undefined_reason": cap.get("capacity_undefined_reason"),
        "capacity_note": cap.get("note"),
        "pca_collapse_ratio": sn.get("pca_collapse_ratio"), "pca_note": sn.get("note"),
        "_assumption": "容量=假设冲击模型；PCA 中性化=压力测试上界，均非充分判据（详见第⑧节）。",
        "_cite": [cite("alpha_beta", "capacity"), cite("alpha_beta", "statistical_neutralization")],
    }

    # ⑤ 抗过拟合稳健性（治理 + critic）
    robustness = {
        "fdr_n_significant": _g(gov, "fdr", "n_significant"),
        "n_gated": gov.get("n_gated"),
        "n_trials_global": gov.get("n_trials_global"),
        "oos_ic_mean": _g(gov, "oos_walk_forward", "oos_ic_mean"),
        "oos_sign_consistency": _g(gov, "oos_walk_forward", "oos_sign_consistency"),
        "dsr_note": "DSR/PBO 作诊断非硬判决（样本/试验数撑不起渐近假设）。",
        "cost_sensitivity_breakeven_bps": _g(ab, "cost_sensitivity", "breakeven_roundtrip_bps"),
        "subinterval_sign_consistency": _g(ab, "subinterval_stability", "sign_consistency"),
        "block_bootstrap_same_sign": _g(ab, "sampling_robustness", "block_bootstrap", "same_sign_ratio"),
        "critic_objections": [{"check": o.get("check"), "severity": o.get("severity")}
                              for o in (_g(ab, "critic", "objections", default=[]) or [])],
        "_cite": [cite("governance", "fdr/oos_walk_forward/trial_counter"), cite("alpha_beta", "cost_sensitivity/subinterval_stability/sampling_robustness/critic")],
    }

    # ⑥ 候选对比（原样转引，两层不混排）
    candidate_sec = {
        "single_layer": [{"label": c.get("label"), "overall_color": c.get("overall_color"),
                          "gated_fdr_nw": c.get("gated_fdr_nw"), "rank": c.get("rank"),
                          "core_green_count": c.get("core_green_count")} for c in (cc.get("single_layer") or [])],
        "combo_layer": [{"label": c.get("label"), "overall_color": c.get("overall_color"),
                         "gated_fdr_nw": c.get("gated_fdr_nw"), "gate_kind": c.get("gate_kind"),
                         "rank": c.get("rank"), "core_green_count": c.get("core_green_count")} for c in (cc.get("combo_layer") or [])],
        "ranking_rule": cc.get("ranking_rule"), "disclaimer": cc.get("disclaimer"),
        "_cite": [cite("candidate_comparison", "single_layer/combo_layer/ranking_rule")],
    }

    # ⑦ 样本外/封闭段证据（只转引既有 sealed_ic，绝不新开）
    disc = discovery if _is_ok(discovery) else {}
    sealed_results = [{"card_id": s.get("card_id"), "sealed_ic": s.get("sealed_ic"), "status": s.get("status")}
                      for s in (disc.get("sealed_results") or [])]
    combo_sealed = (cc.get("sealed_review") or [])
    holdout_range = _g(disc, "physical_isolation", "holdout_range")   # 唯一产出点 discovery（删 factor_combo 死回退，评审 nit）
    oos = {
        "evidence_hierarchy": _EVIDENCE_HIERARCHY,
        "oos_walk_forward_ic_mean": _g(gov, "oos_walk_forward", "oos_ic_mean"),
        "discovery_sealed_results": sealed_results,
        "discovery_best_single_sealed": _g(disc, "summary", "best_single_sealed_abs_ic"),
        "combo_sealed_review": combo_sealed,
        "holdout_range": holdout_range,
        "gated_single_factor_sealed": "DATA_GAP：选中的 gated 单因子未单独做封闭段评估；本 run 封闭段仅开一次（仅 discovered cards/combos），不得为出报告再开。",
        "sealed_caveat": "封闭段为一次性核对(corroboration)、单窗口点估计、无置信区间、样本小、未跨候选 family-wise 校正；不参与排序/评分/整体色。",
        "_cite": [cite("discovery", "sealed_results/summary"), cite("discovery", "physical_isolation.holdout_range"),
                  cite("candidate_comparison", "sealed_review"), cite("governance", "oos_walk_forward")],
    }

    # ⑧ 诚实边界：系统级根因 + 局部 caveat + 上游异常分区
    local_caveats = _collect_caveats(named)
    stage_errors = [{"artifact": k, "error": v.get("error")} for k, v in named.items()
                    if isinstance(v, dict) and v.get("error")]
    honest_limits = {
        "system_level_data_gaps": _SYSTEM_DATA_GAPS,
        "local_caveats": local_caveats,
        "stage_errors": stage_errors,
        "completeness_note": "system_level 为已登记缺口、可能不完备；local_caveats 为机械遍历各产物 caveat/note/reason 字段去重所得；上游阶段异常单列、与数据缺口区分。",
    }

    sections = {
        "summary": summary, "reproducibility": reproducibility, "alpha_vs_beta": alpha_beta_sec,
        "risk_capacity": risk_capacity, "robustness": robustness, "candidate_comparison": candidate_sec,
        "out_of_sample": oos, "honest_limits": honest_limits,
    }
    report = {
        "run_id": run_id, "created": mf.get("created"),
        "title": "量化因子尽调报告（历史描述性诊断 · 非投资建议）",
        "sections": sections, "sources": sources, "data_gaps": _SYSTEM_DATA_GAPS,
        "stage_errors": stage_errors, "disclaimer": _DISCLAIMER, "markdown_file": "dossier_report.md",
    }
    report["markdown"] = _render_markdown(report)
    return report


def _md_kv(d: dict, keys: list[tuple[str, str]]) -> list[str]:
    return [f"- {label}：{d.get(k)}" for k, label in keys if d.get(k) is not None]


def _render_markdown(report: dict) -> str:
    """确定性模板渲染（无 LLM），导出字节可复现。"""
    s = report["sections"]
    L: list[str] = []
    L.append(f"# {report['title']}")
    L.append(f"> {_DISCLAIMER}")
    L.append(f"\nrun_id：`{report['run_id']}` · 生成时间：{report.get('created')} · 口径：{_g(s, 'reproducibility', 'caliber_version')} · seed：{_g(s, 'reproducibility', 'seed')}")

    sm = s["summary"]
    L.append("\n## ① 摘要")
    L.append(f"- 被检视候选：`{sm.get('factor_under_review')}`")
    L.append(f"- 头条权威判据（{sm.get('headline_authority')}）：**{'已过 FDR-NW 硬门控' if sm.get('fdr_nw_gated') else '未过 FDR-NW 硬门控'}**（过门控因子 {sm.get('n_gated_factors')} 个）")
    L.append(f"- 辅助·评分卡整体色：{sm.get('auxiliary_scorecard_overall_color')}（{sm.get('auxiliary_scorecard_note')}）")
    L.append(f"- 辅助·封闭段：{sm.get('auxiliary_sealed_note')}")
    L.append(f"- {sm.get('evidence_hierarchy')}")

    rp = s["reproducibility"]
    L.append("\n## ② 口径与可复现")
    L += _md_kv(rp, [("caliber_version", "口径版本"), ("seed", "随机种子"), ("resolution", "数据粒度"),
                     ("range", "区间"), ("roundtrip_bps", "往返成本(bp,假设)")])
    dc = rp.get("data_coverage") or {}
    L.append(f"- 数据覆盖：可用交易日 {dc.get('minute_days_available')}、缺失 {dc.get('minute_days_missing')}、股票 {dc.get('n_symbols')}、样本行 {dc.get('n_rows')}")

    ab = s["alpha_vs_beta"]
    L.append("\n## ③ Alpha vs Beta 归因")
    if ab.get("available"):
        L += _md_kv(ab, [("net_beta", "组合净 beta"), ("residual_alpha_net", "残差 alpha(净)"),
                         ("residual_alpha_significant", "残差 alpha 显著"), ("beta_explained_var_ratio", "beta 解释方差占比"),
                         ("pseudo_alpha_suspected", "疑似 beta 伪 alpha")])
        if ab.get("verdict"):
            L.append(f"- 结论：{ab.get('verdict')}")
    else:
        L.append("- 归因不可用（研究段样本不足）。")

    rc = s["risk_capacity"]
    L.append("\n## ④ 风险与容量（假设维）")
    L.append(f"- 容量近似区间：{rc.get('capacity_aum_range')}（{'超网格上界' if rc.get('capacity_range_censored') else (rc.get('capacity_undefined_reason') or '')}）")
    L.append(f"- 统计风险中性化后 IC 比（压力上界）：{rc.get('pca_collapse_ratio')}")
    L.append(f"- {rc.get('_assumption')}")

    rb = s["robustness"]
    L.append("\n## ⑤ 抗过拟合稳健性")
    L += _md_kv(rb, [("fdr_n_significant", "FDR-NW 显著因子数"), ("n_trials_global", "全局试验数"),
                     ("oos_ic_mean", "样本外 IC 均值"), ("oos_sign_consistency", "样本外符号一致性"),
                     ("cost_sensitivity_breakeven_bps", "盈亏平衡成本(bp)"),
                     ("subinterval_sign_consistency", "子区间同号一致性"), ("block_bootstrap_same_sign", "分块自助同号占比")])
    if rb.get("critic_objections"):
        L.append(f"- 软门控提示：{', '.join(o['check'] for o in rb['critic_objections'])}（medium，不否决）")

    cs = s["candidate_comparison"]
    L.append("\n## ⑥ 候选对比（两层不混排·透明排序·非投资建议）")
    L.append("**第一层 · 过 FDR-NW 硬门控单因子（已多重校正）**")
    for c in cs.get("single_layer") or []:
        L.append(f"- #{c.get('rank')} `{c.get('label')}` · 整体 {c.get('overall_color')} · 绿核心维 {c.get('core_green_count')} · 过门控 {c.get('gated_fdr_nw')}")
    L.append("**第二层 · 探索性 GRPO 组合（NW/FM 未跨候选校正，DATA_GAP）**")
    for c in cs.get("combo_layer") or []:
        L.append(f"- #{c.get('rank')} `{c.get('label')}` · 整体 {c.get('overall_color')} · 绿核心维 {c.get('core_green_count')} · 门控 {c.get('gated_fdr_nw')}")
    if cs.get("ranking_rule"):
        L.append(f"\n_{cs.get('ranking_rule')}_")

    oos = s["out_of_sample"]
    L.append("\n## ⑦ 样本外 / 封闭段证据")
    L.append(f"- {oos.get('evidence_hierarchy')}")
    L.append(f"- 样本外(purged walk-forward) IC 均值：{oos.get('oos_walk_forward_ic_mean')}")
    if oos.get("discovery_sealed_results"):
        L.append(f"- 发现卡封闭段 IC：{[(r.get('card_id'), r.get('sealed_ic')) for r in oos['discovery_sealed_results'][:8]]}")
    if oos.get("combo_sealed_review"):
        L.append(f"- 组合封闭段 IC：{[(r.get('label')[:24], r.get('sealed_ic')) for r in oos['combo_sealed_review'][:8]]}")
    L.append(f"- {oos.get('gated_single_factor_sealed')}")
    L.append(f"- {oos.get('sealed_caveat')}")

    hl = s["honest_limits"]
    L.append("\n## ⑧ 诚实边界与局限")
    L.append("**系统级根因局限（已登记，可能不完备）：**")
    for g in hl.get("system_level_data_gaps") or []:
        L.append(f"- {g}")
    if hl.get("stage_errors"):
        L.append("\n**上游阶段异常（非数据缺口）：**")
        for e in hl["stage_errors"]:
            L.append(f"- {e.get('artifact')}：{str(e.get('error'))[:120]}")
    if hl.get("local_caveats"):
        L.append("\n**各产物 caveat（机械遍历去重，标来源）：**")
        for c in (hl["local_caveats"] or [])[:40]:
            L.append(f"- [{c.get('source')}] {c.get('text')}")

    L.append("\n## ⑨ 引用")
    for src in report.get("sources") or []:
        L.append(f"- runs/{report['run_id']}/{src['artifact']}.json # {src['json_path']}")
    L.append(f"\n---\n{_DISCLAIMER}")
    return "\n".join(str(x) for x in L)
