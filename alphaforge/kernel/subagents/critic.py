"""对抗式 critic 子代理（B-2）：默认怀疑，尽力反驳一个因子/策略发现。

动机（顾问红队意见）：发现循环天然有确认偏误——通过门控的因子容易被当成"真 alpha"。
critic 站在对立面，对证据做一组对抗检验，任何一条严重反驳成立即判定"未通过"。机械检验为准，
可选的 LLM 红队仅作附加意见（与机械判定隔离，不能翻转），延续 M-6 的机械/人工分离原则。

evidence 是宽松字典，critic 按可得字段自适应（缺字段则跳过对应检验）：
  name / formula / mechanism / expected_sign
  gross_return / net_return / cost_bps          代表组合毛/净日收益与成本
  rank_ic / val_ic                              样本内/验证段 RankIC
  oos_ic / oos_sign_consistency                 purged walk-forward 样本外
  sealed_ic / sealed_status                      封闭段
  mean_turnover / eff_holdings / n_periods       换手 / 集中度 / 样本期
  nw_t_research                                  研究段 Newey-West |t|（软门控，PIT 安全）
  beta_ic_collapse_ratio / beta_explained_var_ratio / port_net_beta  Alpha/Beta 归因标量（软门控，Round 4）
  capacity_aum_upper                             容量上界（软门控，Round 5；假设冲击模型非事实容量）
  cost_breakeven_bps / roundtrip_bps_assumed     盈亏平衡成本 vs 假设成本（软门控，Round 6）
"""

from __future__ import annotations

import json

from alphaforge.kernel import llm

_CRITIC_SYSTEM = (
    "你是量化策略红队评审，立场是【尽力反驳】给定因子是真实可投资 alpha。"
    "只依据给出的证据，不臆造数据。输出一个 JSON：{\"refuted\":true/false,\"reason\":\"一句话\"}。"
)


def _num(x) -> float | None:
    try:
        if x is None:
            return None
        v = float(x)
        return None if (v != v) else v   # NaN 过滤
    except (TypeError, ValueError):
        return None


def critique_factor(evidence: dict, *, use_llm: bool = False, provider: str = "offline", model: str = "") -> dict:
    """对一个因子/策略证据做对抗检验，返回 {survives, score, objections, llm}。

    survives：无 high 级反驳即存活（机械判定，权威）；score：0-1 的稳健度估计。
    """
    obj: list[dict] = []

    def add(check: str, severity: str, detail: str) -> None:
        obj.append({"check": check, "severity": severity, "detail": detail})

    gross = _num(evidence.get("gross_return"))
    net = _num(evidence.get("net_return"))
    exp = evidence.get("expected_sign")
    oos = _num(evidence.get("oos_ic"))
    oos_cons = _num(evidence.get("oos_sign_consistency"))
    sealed = _num(evidence.get("sealed_ic"))
    sealed_status = evidence.get("sealed_status")
    turn = _num(evidence.get("mean_turnover"))
    effn = _num(evidence.get("eff_holdings"))
    nper = _num(evidence.get("n_periods"))
    val_ic = _num(evidence.get("val_ic"))
    rank_ic = _num(evidence.get("rank_ic"))

    # 1) 成本吃掉 alpha：净收益接近零或较毛收益缩水 >80%
    if net is not None:
        if abs(net) < 1e-4:
            add("net_near_zero", "high", f"净日收益 {net:.5f} 接近零，扣成本后无可投资性。")
        elif gross is not None and abs(gross) > 0 and abs(net) < 0.2 * abs(gross):
            add("cost_drag", "high", f"成本吃掉 {(1 - abs(net) / abs(gross)) * 100:.0f}% 毛收益（毛 {gross:.5f}→净 {net:.5f}）。")

    # 2) 样本外符号翻转 / 不稳定
    if oos is not None and exp in (1, -1):
        import math
        if (oos > 0) != (exp > 0) and abs(oos) > 1e-3:
            add("oos_sign_flip", "high", f"样本外 IC {oos:.4f} 与经济先验方向 {exp:+d} 相反。")
        elif math.isclose(oos, 0.0, abs_tol=5e-3):
            add("oos_vanishes", "medium", f"样本外 IC {oos:.4f} 几近消失。")
    if oos_cons is not None and oos_cons < 0.6:
        add("oos_inconsistent", "medium", f"样本外各折符号一致仅 {oos_cons * 100:.0f}%（<60%）。")

    # 3) 封闭段未复现
    if sealed_status == "sealed_failed":
        add("sealed_failed", "high", "封闭段未复现（机械门控判定 sealed_failed）。")
    elif sealed is not None and abs(sealed) < 0.01:
        add("sealed_weak", "medium", f"封闭段 IC {sealed:.4f} 偏弱（<0.01）。")

    # 4) 高换手且净收益单薄
    if turn is not None and turn > 0.8 and net is not None and abs(net) < 5e-4:
        add("high_turnover_thin", "medium", f"换手 {turn:.2f} 高而净收益 {net:.5f} 单薄，成本敏感。")

    # 5) 持仓过度集中（少数票 → 脆弱）
    if effn is not None and effn < 8:
        add("concentration", "medium", f"有效持仓仅 {effn:.1f} 只，结论易被少数票主导。")

    # 6) 样本期过短
    if nper is not None and nper < 20:
        add("short_sample", "medium", f"有效样本期仅 {nper:.0f}，统计力不足。")

    # 7) IC 本身弱
    ic_for_weak = val_ic if val_ic is not None else rank_ic
    if ic_for_weak is not None and abs(ic_for_weak) < 0.01:
        add("weak_ic", "low", f"RankIC {ic_for_weak:.4f} 弱（<0.01）。")

    # 8) 研究段显著性弱（软门控）：研究段 NW |t| < 1.0 统计支撑不足。
    #    仅用研究段 NW t（PIT 安全，来自 research.copy()），严禁用末尾全样本显著性（含 holdout）。medium 不硬否决。
    nw_t_research = _num(evidence.get("nw_t_research"))
    if nw_t_research is not None and nw_t_research < 1.0:
        add("weak_significance", "medium", f"研究段 NW |t| {nw_t_research:.2f} 弱（<1.0），统计支撑不足。")

    # 9) 疑似 beta 伪 alpha（软门控，Round 4）：剥离市场 beta 后信号塌缩，或组合收益由净 beta 主导。
    #    判据：beta 中性化后 IC 相对 style 中性化 IC 塌缩 <0.5 倍，或 组合 beta 解释方差占比>0.5 且净|beta|大。
    #    阈值为工程启发式（无统计保证）；IC 塌缩亦可能源于与市场因子共线，非充分证明无独立 alpha。
    #    medium 不翻转机械判定；归因仅用研究段净收益（PIT 安全，不碰 holdout，调用方保证）。
    collapse = _num(evidence.get("beta_ic_collapse_ratio"))      # ic(style+beta 中性化) / ic(style 中性化)
    share = _num(evidence.get("beta_explained_var_ratio"))       # 组合收益方差里 beta 解释占比（R²）
    pbeta = _num(evidence.get("port_net_beta"))
    if (collapse is not None and 0 <= collapse < 0.5) or \
       (share is not None and share > 0.5 and pbeta is not None and abs(pbeta) > 0.7):
        add("pseudo_alpha_beta", "medium",
            "剥离市场 beta 后 IC 大幅塌缩或组合净 beta 主导收益方差，疑似 beta 伪 alpha（启发式阈值；"
            "IC 塌缩亦可能源于与市场因子共线，非充分证明无独立信息）。")

    # 10) 容量过小（软门控，Round 5）：假设冲击模型下容量上界过低 → 净 alpha 难以承载实盘资金。
    #     仅容量进门控（统计风险中性化塌缩不进门控：病态/共线下会误杀真因子）。阈值与冲击系数均为假设，medium 不否决。
    cap_upper = _num(evidence.get("capacity_aum_upper"))
    if cap_upper is not None and cap_upper < 1e8:   # < 1 亿元（启发式，基于假设冲击模型 DATA_GAP，非事实容量）
        add("low_capacity", "medium",
            f"假设冲击模型下容量上界约 {cap_upper / 1e8:.2f} 亿元（<1 亿），净 alpha 难承载实盘资金（容量为假设非事实）。")

    # 11) 成本不稳健（软门控，Round 6）：盈亏平衡 roundtrip 低于当前假设成本 → 净 alpha 扛不住既定成本。
    be = _num(evidence.get("cost_breakeven_bps"))
    rt = _num(evidence.get("roundtrip_bps_assumed"))
    if be is not None and rt is not None and be < rt:
        add("cost_breakeven", "medium",
            f"盈亏平衡 roundtrip {be:.1f}bp < 当前假设成本 {rt:.1f}bp，净 alpha 扛不住既定成本（成本为假设，研究段口径）。")

    n_high = sum(1 for o in obj if o["severity"] == "high")
    n_med = sum(1 for o in obj if o["severity"] == "medium")
    survives = n_high == 0
    score = max(0.0, 1.0 - 0.5 * n_high - 0.2 * n_med - 0.05 * sum(1 for o in obj if o["severity"] == "low"))

    llm_note = None
    if use_llm:
        llm_note = _llm_redteam(evidence, provider, model)

    if survives and not obj:
        verdict = "对抗检验未发现严重反驳，可进入更严格验证。"
    elif survives:
        verdict = "存活，但存在需关注的弱点：" + "；".join(o["detail"] for o in obj if o["severity"] != "low")
    else:
        verdict = "被对抗检验否决：" + "；".join(o["detail"] for o in obj if o["severity"] == "high")

    return {
        "survives": bool(survives),
        "score": round(score, 3),
        "n_high": n_high, "n_medium": n_med,
        "objections": obj,
        "verdict": verdict,
        "llm": llm_note,
        "note": "机械对抗检验为准；LLM 红队仅附加意见，不翻转机械判定（同 M-6 机械/人工分离）。",
    }


def _llm_redteam(evidence: dict, provider: str, model: str) -> dict | None:
    fields = {k: evidence.get(k) for k in
              ("name", "formula", "mechanism", "expected_sign", "gross_return", "net_return",
               "val_ic", "oos_ic", "sealed_ic", "mean_turnover", "eff_holdings", "n_periods")
              if evidence.get(k) is not None}
    prompt = ("请尽力反驳下面这个分钟线因子是真实可投资 alpha（考虑成本、过拟合、样本外、换手、集中度）。\n"
              f"证据：{json.dumps(fields, ensure_ascii=False)}\n"
              "输出 JSON：{\"refuted\":true/false,\"reason\":\"一句话\"}。")
    text = llm.complete(prompt, _CRITIC_SYSTEM, provider, model, timeout=60)
    if not text:
        return None
    s, e = text.find("{"), text.rfind("}")
    if s < 0 or e <= s:
        return None
    try:
        o = json.loads(text[s:e + 1])
        return {"refuted": bool(o.get("refuted")), "reason": str(o.get("reason", ""))}
    except (json.JSONDecodeError, TypeError):
        return None
