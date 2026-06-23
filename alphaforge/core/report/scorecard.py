"""可投资性评分卡（Round 6）：透明分维红绿灯矩阵，不出加权综合单分。

设计评审一致裁决：把 alpha 独立性/显著性/容量/衰减/regime/成本/子区间/抽样 加权成一个综合分会黑箱化，
抹掉各维既有 caveat（容量=假设、PCA=压力上界、衰减/regime=非预测），违反铁律。故本卡：
- 每维独立给 红/黄/绿/灰 + 原始数值 + 透明规则 + 该维原 caveat + is_assumption/pit_safe 角标；
- 不输出加权总分、不输出单一 PASS/FAIL；
- 综合层只用现成门控语义：硬门控=FDR-NW gated（gov.gated_top_factors 含 top_fid），软门控=critic medium 仅罗列；
- 保守聚合：任一【PIT 安全且非假设】维为红 → 整体红；假设/非 PIT 维即使红也不单独翻红整体，只挂角标列出。
本卡是历史描述性诊断，非对未来收益的预测，非可投资性背书。
"""

from __future__ import annotations


def _ok(x) -> bool:
    return isinstance(x, dict) and not x.get("error") and x.get("available", True)


def _num(x):
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def _dim(name: str, color: str, value, rule: str, caveat: str = "",
         is_assumption: bool = False, pit_safe: bool = True) -> dict:
    return {"dimension": name, "color": color, "value": value, "rule": rule,
            "caveat": caveat, "is_assumption": is_assumption, "pit_safe": pit_safe}


def build_scorecard(single: dict, governance: dict, alpha_beta: dict,
                    top_fid: str, roundtrip_bps: float = 20.0) -> dict:
    """组装透明分维矩阵（只读既有产物、不重算、不加权）。"""
    ab = alpha_beta if isinstance(alpha_beta, dict) else {}
    dims: list[dict] = []

    # —— PIT 安全、非假设维（可翻红整体）——
    icc = ab.get("ic_collapse") or {}
    if _ok(icc):
        r = _num(icc.get("collapse_ratio"))
        c = "gray" if r is None else ("green" if r >= 0.7 else ("yellow" if r >= 0.4 else "red"))
        dims.append(_dim("alpha 独立性(剥离 beta 后 IC 留存)", c, r,
                         "beta 中性化后 |IC|/style 中性化 |IC|：≥0.7 绿 / 0.4–0.7 黄 / <0.4 红",
                         icc.get("note", ""), pit_safe=True))
    else:
        dims.append(_dim("alpha 独立性(剥离 beta 后 IC 留存)", "gray", None, "ic_collapse 不可用", pit_safe=True))

    pa = ab.get("portfolio_attribution") or {}
    if _ok(pa):
        if pa.get("pseudo_alpha_suspected"):
            c = "red"
        elif pa.get("residual_alpha_significant"):
            c = "green"
        else:
            c = "yellow"
        dims.append(_dim("残差 alpha 显著性(剥离 beta 后)", c, _num(pa.get("residual_alpha_t_nw")),
                         "残差 alpha |t|≥2 且非疑似 beta 伪 alpha 绿 / 疑似 beta 伪 alpha 红 / 否则黄",
                         pa.get("caveat", ""), pit_safe=True))
    else:
        dims.append(_dim("残差 alpha 显著性(剥离 beta 后)", "gray", None, "归因不可用（研究段样本不足）", pit_safe=True))

    cs = ab.get("cost_sensitivity") or {}
    if _ok(cs):
        be = _num(cs.get("breakeven_roundtrip_bps"))
        c = "gray" if be is None else ("green" if be >= 1.5 * roundtrip_bps else ("yellow" if be >= roundtrip_bps else "red"))
        dims.append(_dim("成本稳健性(盈亏平衡成本)", c, be,
                         f"盈亏平衡 roundtrip ≥1.5×当前({roundtrip_bps}bp) 绿 / ≥当前 黄 / <当前 红",
                         cs.get("note", ""), pit_safe=True))
    else:
        dims.append(_dim("成本稳健性(盈亏平衡成本)", "gray", None, "成本敏感性不可用", pit_safe=True))

    sub = ab.get("subinterval_stability") or {}
    if _ok(sub):
        sc = _num(sub.get("sign_consistency"))
        c = "gray" if sc is None else ("green" if sc >= 0.99 else ("yellow" if sc >= 0.5 else "red"))
        dims.append(_dim("子区间稳定性(研究段三分同号)", c, sc,
                         "各子段 IC 同号一致性：=1 绿 / 0.5–1 黄 / <0.5 红",
                         sub.get("note", ""), pit_safe=True))
    else:
        dims.append(_dim("子区间稳定性(研究段三分同号)", "gray", None,
                         (sub.get("reason") or "子区间不可用"), pit_safe=True))

    bb = (ab.get("sampling_robustness") or {}).get("block_bootstrap") or {}
    if _ok(bb):
        ss = _num(bb.get("same_sign_ratio"))
        c = "gray" if ss is None else ("green" if ss >= 0.9 else ("yellow" if ss >= 0.7 else "red"))
        dims.append(_dim("抽样稳健性(分块自助 IC 同号)", c, ss,
                         "分块自助 IC 均值同号占比：≥0.9 绿 / 0.7–0.9 黄 / <0.7 红",
                         bb.get("note", ""), pit_safe=True))
    else:
        dims.append(_dim("抽样稳健性(分块自助 IC 同号)", "gray", None,
                         (bb.get("reason") or "分块自助不可用"), pit_safe=True))

    # —— 假设/非 PIT 维（红只挂角标、不单独翻红整体）——
    cap = ab.get("capacity") or {}
    if _ok(cap):
        rng = cap.get("capacity_aum_range")
        if rng is None:
            c, val = "gray", None
        else:
            up = float(rng[1])
            c = "green" if (cap.get("capacity_range_censored") or up >= 1e9) else ("yellow" if up >= 1e8 else "red")
            val = up
        dims.append(_dim("容量(假设冲击模型)", c, val,
                         "容量上界 ≥10亿/超网格 绿 / 1–10亿 黄 / <1亿 红",
                         cap.get("note", ""), is_assumption=True, pit_safe=False))

    sn = ab.get("statistical_neutralization") or {}
    if _ok(sn):
        pr = _num(sn.get("pca_collapse_ratio"))
        c = "gray" if pr is None else ("green" if pr >= 0.5 else "yellow")   # 压力上界，最差也只黄不红
        dims.append(_dim("统计风险压力(PCA 中性化上界)", c, pr,
                         "PCA 后/beta 后 |IC| 比：≥0.5 绿，否则黄（压力上界，非充分判据，故不判红）",
                         sn.get("note", ""), is_assumption=True, pit_safe=False))

    dc = ab.get("decay") or {}
    if isinstance(dc, dict):
        if dc.get("decay_suspected") is True:
            c, val = "red", dc.get("last_over_first_ic")
        elif dc.get("decay_suspected") is None:
            c, val = "gray", None
        else:
            c, val = "green", dc.get("last_over_first_ic")
        dims.append(_dim("样本外 IC 衰减", c, val,
                         "各折样本外 IC 走弱迹象：无 绿 / 有 红 / 折数不足 灰",
                         dc.get("note", ""), is_assumption=False, pit_safe=False))

    fr = ab.get("regime_fragility") or {}
    if isinstance(fr, dict) and fr:
        flags = [(fr.get("vol_regime") or {}).get("fragile_flag"), (fr.get("trend_regime") or {}).get("fragile_flag")]
        if any(f is True for f in flags):
            c = "red"
        elif all(f is None for f in flags):
            c = "gray"
        else:
            c = "green"
        dims.append(_dim("市场状态稳健(择时依赖)", c, None,
                         "任一状态脆弱(变号/最弱段近失效) 红 / 均稳健 绿 / 样本不足 灰",
                         "历史时点依赖性诊断，非对未来市场状态的预测。", is_assumption=False, pit_safe=False))

    cr = ab.get("crowding") or {}
    if isinstance(cr, dict) and cr:
        if cr.get("mean_turnover") is None and cr.get("independent_residual_ic") is None:
            c = "gray"               # 换手与残差 IC 均缺 → 无法评估拥挤（≠"未检出拥挤"，评审 minor）
        else:
            c = "red" if cr.get("crowded_flag") else "green"
        dims.append(_dim("拥挤/容量启发", c, _num(cr.get("mean_turnover")),
                         "高换手且独立残差 IC≈0 红 / 否则绿（启发式）",
                         cr.get("note", ""), is_assumption=True, pit_safe=False))

    pn = ab.get("param_neighborhood") or {}
    if isinstance(pn, dict):
        if not _ok(pn):
            dims.append(_dim("参数邻域(家族 2 点对照)", "gray", None,
                             (pn.get("reason") or "无同族邻窗"), is_assumption=True, pit_safe=False))
        elif pn.get("degenerate"):
            dims.append(_dim("参数邻域(家族 2 点对照)", "gray", None,
                             "15 分钟日内重置下窗口塌缩、邻窗不可分辨（待 1 分钟数据）",
                             pn.get("note", ""), is_assumption=True, pit_safe=False))
        else:
            ss2 = pn.get("same_sign_across_windows")
            c = "green" if ss2 else ("yellow" if ss2 is False else "gray")
            dims.append(_dim("参数邻域(家族 2 点对照)", c, None,
                             "家族内现有窗 IC 同号 绿 / 异号 黄（2 点离散对照，不判参数峰）",
                             pn.get("note", ""), is_assumption=True, pit_safe=False))

    # —— 综合：硬门控 + 保守聚合 + 软门控罗列（不加权、无总分）——
    gated_list = (governance or {}).get("gated_top_factors") if isinstance(governance, dict) else None
    gated = bool(gated_list and top_fid in gated_list)
    core = [d for d in dims if d["pit_safe"] and not d["is_assumption"]]
    red_core = [d["dimension"] for d in core if d["color"] == "red"]
    yellow_core = [d for d in core if d["color"] == "yellow"]
    assumption_red = [d["dimension"] for d in dims if (d["is_assumption"] or not d["pit_safe"]) and d["color"] == "red"]
    objections = []
    crit = ab.get("critic") or {}
    for o in (crit.get("objections") or []):
        if o.get("severity") == "medium":
            objections.append({"check": o.get("check"), "detail": o.get("detail")})

    core_green = [d for d in core if d["color"] == "green"]
    if red_core:
        overall = "red"
    elif yellow_core or assumption_red or objections:
        overall = "yellow"
    elif core_green:                 # 至少一条 PIT 安全核心维确为绿，才允许整体绿
        overall = "green"
    else:
        overall = "gray"             # 核心维全灰：证据不足，不把"零证据"冒充为通过（评审 major）

    return {
        "factor": top_fid, "dimensions": dims,
        "gated_fdr_nw": gated, "overall_color": overall,
        "red_core_dimensions": red_core, "assumption_red_dimensions": assumption_red,
        "soft_objections": objections, "roundtrip_bps": roundtrip_bps,
        "aggregation_rule": ("无加权总分。整体色：任一【PIT 安全且非假设】核心维为红→红；否则有核心维黄/有假设维红/"
                             "有 medium 软门控→黄；否则需至少一条核心维确为绿才判绿，核心维全灰→灰（证据不足，不冒充通过）。"
                             "硬门控为 FDR-NW（gated_fdr_nw），软门控 medium 不翻转机械判定。"),
        "disclaimer": "历史描述性诊断面板，非对未来收益的预测，非可投资性背书；假设维(容量/PCA/参数邻域)与非 PIT 维(衰减/regime/拥挤)仅供参考、不单独决定整体色。",
    }
