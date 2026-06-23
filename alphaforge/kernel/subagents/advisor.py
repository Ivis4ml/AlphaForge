"""确定性的 advisor 交叉评审（Round 11，参考任务-C 的产品内评审做法并接到本项目更深的尽调产物）。

设计原则（与本项目诚实铁律一致）：
- 只复核【已生成】的产物证据，绝不重算、绝不补造数字、绝不翻转机械门控（FDR-NW / 无前视）。
- 六个 advisor 各自从一个角度给出 score(0-100) + verdict(pass/watch/fail) + findings；
  findings 的 evidence 字段以产物名开头（如 "alpha_beta.portfolio_attribution..."），供前端 Evidence Map 把发现映射回证据来源。
- 额外做一层"Agent 过程自审"：审计本次运行自己的事件流（推理覆盖 / 产物锚点 / 最长静默间隔），
  量化 Agent reasoning 的可追溯性。
- 无实测值时不下结论；汇总裁决遵循"任一 high 阻断即 fail"的保守口径。

可选 LLM 深化（deepen_review_memo）走双轨 llm，不可用时回退确定性叙事，不影响本评审产物本身。
"""

from __future__ import annotations

import datetime as _dt
from typing import Any


def _num(x: Any) -> float | None:
    try:
        if x is None:
            return None
        v = float(x)
        return None if v != v else v
    except (TypeError, ValueError):
        return None


def _verdict(score: int, has_blocker: bool = False) -> str:
    if has_blocker or score < 45:
        return "fail"
    if score < 75:
        return "watch"
    return "pass"


def _clip(score: float) -> int:
    return int(max(0, min(100, round(score))))


def _finding(severity: str, title: str, detail: str, evidence: str, action: str) -> dict:
    return {"severity": severity, "title": title, "detail": detail, "evidence": evidence, "action": action}


# ---------------------------------------------------------------------------
# 事件流过程自审（Agent traceability）
# ---------------------------------------------------------------------------

def _event_ts_ms(ev: dict) -> int | None:
    ts = ev.get("ts")
    if not isinstance(ts, str) or not ts:
        return None
    try:
        parsed = _dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return int(parsed.timestamp() * 1000)


def _has_reasoning(ev: dict) -> int:
    """本项目事件无结构化 reasoning 字段，用 thinking/detail 计推理覆盖（detail 与 thinking 相同不重复计）。"""
    n = 0
    thinking = ev.get("thinking")
    detail = ev.get("detail")
    if thinking:
        n += 1
    if detail and detail != thinking:
        n += 1
    return n


def event_audit_summary(events: list[dict] | dict | None) -> dict:
    """把事件流压成可审计的汇总指标。传入已是 dict 时原样返回（便于测试注入）。"""
    if isinstance(events, dict):
        return events
    if not isinstance(events, list):
        return {}
    evs = [e for e in events if isinstance(e, dict)]
    reasoning_blocks = 0
    reasoning_details = 0
    artifact_events = 0
    progress_events = 0
    warn_events = 0
    bad_events = 0
    phases: set[str] = set()
    timed: list[tuple[dict, int]] = []
    for ev in evs:
        level = ev.get("level") or "info"
        kind = ev.get("kind")
        if level == "warn" or kind == "warn":
            warn_events += 1
        if level == "bad":
            bad_events += 1
        if ev.get("phase"):
            phases.add(str(ev.get("phase")))
        if ev.get("artifact"):
            artifact_events += 1
        # 进度心跳近似：info 级且带数值进度的事件（如"因子计算 i/n"）
        if kind == "info" and isinstance(ev.get("metrics"), dict):
            progress_events += 1
        n_reason = _has_reasoning(ev)
        if n_reason:
            reasoning_blocks += 1
            reasoning_details += n_reason
        ts_ms = _event_ts_ms(ev)
        if ts_ms is not None:
            timed.append((ev, ts_ms))
    summary = {
        "total_events": len(evs),
        "reasoning_blocks": reasoning_blocks,
        "reasoning_details": reasoning_details,
        "artifact_events": artifact_events,
        "progress_events": progress_events,
        "warn_events": warn_events,
        "bad_events": bad_events,
        "phase_count": len(phases),
    }
    if len(timed) >= 2:
        first_ev, first_ms = timed[0]
        last_ev, last_ms = timed[-1]
        max_gap_ms = 0
        max_gap_after: dict | None = None
        long_gap_events = 0
        for i in range(1, len(timed)):
            prev_ev, prev_ms = timed[i - 1]
            _, cur_ms = timed[i]
            gap = max(0, cur_ms - prev_ms)
            if gap >= 120_000:
                long_gap_events += 1
            if gap > max_gap_ms:
                max_gap_ms = gap
                max_gap_after = prev_ev
        summary.update({
            "timed_events": len(timed),
            "first_ts": first_ev.get("ts"),
            "last_ts": last_ev.get("ts"),
            "duration_seconds": round(max(0, last_ms - first_ms) / 1000, 3),
            "max_gap_seconds": round(max_gap_ms / 1000, 3),
            "long_gap_events": long_gap_events,
        })
        if max_gap_after:
            summary.update({
                "max_gap_after_seq": max_gap_after.get("seq"),
                "max_gap_after_title": max_gap_after.get("title"),
                "max_gap_after_phase": max_gap_after.get("phase"),
            })
    return summary


def _process_audit(summary: dict) -> dict:
    min_events, min_reasoning, min_artifacts, max_gap_warn = 12, 8, 5, 120
    total = int(summary.get("total_events") or 0)
    reasoning = int(summary.get("reasoning_blocks") or 0)
    artifacts = int(summary.get("artifact_events") or 0)
    bad = int(summary.get("bad_events") or 0)
    warn = int(summary.get("warn_events") or 0)
    progress = int(summary.get("progress_events") or 0)
    max_gap = _num(summary.get("max_gap_seconds")) or 0
    sparse = total < min_events or reasoning < min_reasoning
    weak_artifacts = artifacts < min_artifacts
    long_gap = max_gap > max_gap_warn
    status = "fail" if bad else ("watch" if sparse or weak_artifacts or warn or long_gap else "pass")
    timing = f"，最长静默 {max_gap:.0f}s" if summary.get("max_gap_seconds") is not None else ""
    return {
        "status": status,
        "summary": (
            f"事件 {total} 条，推理块 {reasoning} 个，产物锚点 {artifacts} 个，"
            f"进度心跳 {progress} 条，warn/bad={warn}/{bad}{timing}。"
        ),
        "totals": summary,
        "thresholds": {
            "min_events": min_events,
            "min_reasoning_blocks": min_reasoning,
            "min_artifact_events": min_artifacts,
            "max_gap_warn_seconds": max_gap_warn,
        },
    }


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def _best_portfolio_row(portfolio: dict) -> dict:
    rows = (portfolio or {}).get("comparison") or []
    if not rows:
        return {}
    return max(rows, key=lambda r: _num(r.get("net_realized_mean")) if _num(r.get("net_realized_mean")) is not None else -1e9)


def build_advisor_review(
    *,
    manifest: dict | None = None,
    data_quality: dict | None = None,
    single_factor: dict | None = None,
    governance: dict | None = None,
    significance: dict | None = None,
    portfolio: dict | None = None,
    alpha_beta: dict | None = None,
    scorecard: dict | None = None,
    candidate_comparison: dict | None = None,
    discovery: dict | None = None,
    factor_combo: dict | None = None,
    trade_tape: dict | None = None,
    dossier_report: dict | None = None,
    event_audit: list[dict] | dict | None = None,
) -> dict:
    """从本次运行的既有产物构造多 advisor 交叉评审产物。"""
    # 失败态归一（复审 major）：上游 _safe 失败时产物是 {"error":...}（非空 dict）。把报错/缺失产物一律视为
    # "不可用"→{}，使下方 `if <产物> and ...` 守卫自然跳过——绝不把"报错"读成"门控失败"而伪造 all_pass=false。
    _named = {
        "manifest": manifest, "data_quality": data_quality, "single_factor": single_factor,
        "governance": governance, "significance": significance, "portfolio": portfolio,
        "alpha_beta": alpha_beta, "scorecard": scorecard, "candidate_comparison": candidate_comparison,
        "discovery": discovery, "factor_combo": factor_combo, "trade_tape": trade_tape,
        "dossier_report": dossier_report,
    }
    _errored = {n for n, p in _named.items() if isinstance(p, dict) and p.get("error")}

    def _avail(p) -> bool:
        return isinstance(p, dict) and bool(p) and not p.get("error")

    manifest = manifest if _avail(manifest) else {}
    data_quality = data_quality if _avail(data_quality) else {}
    single_factor = single_factor if _avail(single_factor) else {}
    governance = governance if _avail(governance) else {}
    significance = significance if _avail(significance) else {}
    portfolio = portfolio if _avail(portfolio) else {}
    alpha_beta = alpha_beta if _avail(alpha_beta) else {}
    scorecard = scorecard if _avail(scorecard) else {}
    candidate_comparison = candidate_comparison if _avail(candidate_comparison) else {}
    discovery = discovery if _avail(discovery) else {}
    factor_combo = factor_combo if _avail(factor_combo) else {}
    trade_tape = trade_tape if _avail(trade_tape) else {}
    dossier_report = dossier_report if _avail(dossier_report) else {}

    def _miss(name: str) -> str:
        return "报错不可用" if name in _errored else "缺失"

    advisors: list[dict] = []
    checklist: list[dict] = []

    def add_check(item: str, status: str, evidence: str) -> None:
        checklist.append({"item": item, "status": status, "evidence": evidence})

    # 1) 数据底座与 PIT --------------------------------------------------------
    data_findings: list[dict] = []
    dq_ok = bool(data_quality.get("ok"))
    meta = manifest.get("data_meta") or {}
    n_symbols = meta.get("n_symbols")
    n_days = meta.get("minute_days_available")
    add_check("真实分钟数据面板已生成", "pass" if n_symbols and n_days else "watch", f"manifest.data_meta n_symbols={n_symbols}, n_days={n_days}")
    add_check("数据质量自检通过", "pass" if dq_ok else ("fail" if data_quality else "watch"),
              f"data_quality.ok={dq_ok}" if data_quality else f"data_quality {_miss('data_quality')}")
    if not dq_ok and data_quality:
        data_findings.append(_finding(
            "high", "数据质量门控未完全通过",
            "存在缺口、重复、对齐或样本覆盖问题，后续因子结论只能作为探索。",
            "data_quality.ok=false", "先修复数据缺口或缩小到质量稳定的区间，再发布策略结论。"))
    if n_symbols and int(n_symbols) < 20:
        data_findings.append(_finding(
            "medium", "股票覆盖偏窄",
            "横截面因子需要足够股票数支撑 RankIC 与组合分散度。",
            f"manifest.data_meta.n_symbols={n_symbols}", "商用运行建议使用完整流动性股票池，并在 UI 标注样本覆盖。"))
    data_score = 90 if dq_ok else (45 if data_quality else 60)
    if n_symbols and int(n_symbols) < 20:
        data_score -= 15
    advisors.append({
        "id": "data_advisor", "name": "数据 Advisor", "role": "PIT 数据、覆盖度与质量门控",
        "score": _clip(data_score), "verdict": _verdict(_clip(data_score), has_blocker=bool(data_quality) and not dq_ok),
        "summary": ("数据底座可用于继续研究。" if dq_ok else "数据底座需要先修复或降级为探索。") if data_quality else "未提供数据质量产物。",
        "findings": data_findings,
    })

    # 2) 统计显著性与 IC -------------------------------------------------------
    quant_findings: list[dict] = []
    rank = single_factor.get("ranking") or []
    top = rank[0] if rank else {}
    top_ic = _num(top.get("rank_ic"))
    sig_level = significance.get("level")
    nw_t = _num((significance.get("rank_ic_nw") or {}).get("t_nw"))
    fm_t = _num((significance.get("fama_macbeth") or {}).get("t_nw"))
    add_check("单因子评估完成", "pass" if rank else ("fail" if single_factor else "watch"),
              f"single_factor.ranking 共 {len(rank)} 项" if single_factor else f"single_factor {_miss('single_factor')}")
    add_check("Newey-West / Fama-MacBeth 显著性产物存在", "pass" if significance.get("rank_ic_nw") else "watch", f"significance.level={sig_level}")
    if rank and top_ic is None:
        quant_findings.append(_finding(
            "high", "缺少可排序的 top 因子", "无法定位代表性因子，后续交易与组合产物解释力不足。",
            "single_factor.ranking 无有效 rank_ic", "检查因子矩阵是否为空或因子池上限是否过低。"))
    elif top_ic is not None and abs(top_ic) < 0.01:
        quant_findings.append(_finding(
            "medium", "Top 因子 RankIC 偏弱", "代表因子横截面排序能力偏弱，易被交易成本与噪声吞掉。",
            f"single_factor.ranking[0].rank_ic={top_ic:.5f}", "扩大样本期，优先寻找跨状态稳定而非单段尖峰的因子。"))
    if sig_level in ("warn", "bad"):
        quant_findings.append(_finding(
            "medium", "显著性结论需观察", "HAC 或 Fama-MacBeth 证据不足，未到生产结论强度。",
            f"significance.level={sig_level}, nw_t={nw_t}, fm_t={fm_t}", "在 sealed / OOS 通过前，将策略标记为 research-only。"))
    quant_score = 55
    if top_ic is not None:
        quant_score += min(25, int(abs(top_ic) / 0.05 * 25))
    if sig_level == "good":
        quant_score += 15
    elif sig_level in ("warn", "bad"):
        quant_score -= 10
    advisors.append({
        "id": "quant_advisor", "name": "量化 Advisor", "role": "统计显著性、IC 稳健性与可复现性",
        "score": _clip(quant_score), "verdict": _verdict(_clip(quant_score), has_blocker=bool(rank) and top_ic is None),
        "summary": (f"代表因子 {top.get('factor_id', '—')}，RankIC={top_ic if top_ic is not None else '—'}，显著性={sig_level or '—'}。") if rank else "未提供单因子评估产物。",
        "findings": quant_findings,
    })

    # 3) 治理门控 -------------------------------------------------------------
    gov_findings: list[dict] = []
    no_lookahead = bool((governance.get("no_lookahead") or {}).get("all_pass"))
    n_gated = int(governance.get("n_gated") or 0)
    n_trials = governance.get("n_trials_global")
    add_check("无未来函数检测通过", "pass" if no_lookahead else ("fail" if governance else "watch"),
              f"governance.no_lookahead.all_pass={no_lookahead}" if governance else f"governance {_miss('governance')}")
    add_check("FDR 后仍有候选过硬门控", "pass" if n_gated > 0 else "watch", f"governance.n_gated={n_gated}")
    add_check("全局试验预算已记录", "pass" if n_trials else "watch", f"governance.n_trials_global={n_trials}")
    if governance and not no_lookahead:
        gov_findings.append(_finding(
            "high", "未来函数检测未通过", "任何泄漏风险都会使分钟线 alpha 结论不可商用。",
            "governance.no_lookahead.all_pass=false", "定位失败因子或特征窗口，修复前禁止进入生产候选。"))
    if governance and n_gated == 0:
        gov_findings.append(_finding(
            "medium", "无因子通过 FDR 硬门控", "系统回退到最强 |IC| 仅供探索展示，不能当作已验证 alpha。",
            "governance.n_gated=0", "UI 标 research-only，并扩大样本 / 优化候选生成。"))
    # 缺产物给中性基线（与 data/quant/ab 口径一致），不因"无产物"独自落 fail（复审 minor）。
    gov_score = 60 if not governance else (85 if no_lookahead else 25) + (10 if n_gated > 0 else -15) + (5 if n_trials else -5)
    advisors.append({
        "id": "governance_advisor", "name": "治理 Advisor", "role": "无前视、FDR/DSR/PBO 与试验预算",
        "score": _clip(gov_score), "verdict": _verdict(_clip(gov_score), has_blocker=bool(governance) and not no_lookahead),
        "summary": (f"过硬门控因子 {n_gated} 个；全局试验数 {n_trials or '—'}。") if governance else "未提供治理产物。",
        "findings": gov_findings,
    })

    # 4) Alpha/Beta 与容量（本项目独有的更深尽调）-----------------------------
    ab_findings: list[dict] = []
    pa = alpha_beta.get("portfolio_attribution") or {}
    cap = alpha_beta.get("capacity") or {}
    neu = alpha_beta.get("statistical_neutralization") or {}
    pa_ok = bool(pa.get("available"))
    pseudo = bool(pa.get("pseudo_alpha_suspected"))
    leverage = bool(pa.get("leverage_like"))
    beta_dom = bool(pa.get("beta_dominates_variance"))
    alpha_sig = bool(pa.get("residual_alpha_significant"))
    beta_var = _num(pa.get("beta_explained_var_ratio"))
    cap_ok = bool(cap.get("available"))
    cap_range = cap.get("capacity_aum_range")
    cap_reason = cap.get("capacity_undefined_reason")
    base_sharpe = _num(cap.get("baseline_sharpe"))
    neu_reliable = bool(neu.get("reliable"))
    add_check("Alpha/Beta 归因已生成（research 段）", "pass" if pa_ok else "watch", f"alpha_beta.portfolio_attribution.available={pa_ok}")
    add_check("容量曲线已生成", "pass" if cap_ok else "watch", f"alpha_beta.capacity.available={cap_ok}")
    add_check("统计中性化阶梯自由度可靠", "pass" if neu_reliable else "watch", f"alpha_beta.statistical_neutralization.reliable={neu_reliable}")
    if pa_ok and pseudo:
        ab_findings.append(_finding(
            "high" if (leverage and beta_dom) else "medium",
            "疑似伪 alpha（超额可能主要来自 beta）",
            "若超额主要由对指数的暴露解释，则等价于对指数加杠杆，并非真正的横截面 alpha。",
            f"alpha_beta.portfolio_attribution.pseudo_alpha_suspected=true, beta_explained_var_ratio={beta_var}, leverage_like={leverage}",
            "在剥离 beta 后重估超额；若残差 alpha 不显著，将策略定位为 beta 暴露而非 alpha。"))
    if pa_ok and not alpha_sig:
        ab_findings.append(_finding(
            "medium", "残差 alpha 不显著",
            "剥离市场 beta 后的残差收益未达显著，尚不能宣称稳定的真 alpha。",
            f"alpha_beta.portfolio_attribution.residual_alpha_significant=false, t_nw={_num(pa.get('residual_alpha_t_nw'))}",
            "扩大样本 / 改善信号，在显著前按 research-only 对待。"))
    if cap_ok and not cap_range and cap_reason == "base_sharpe_nonpositive":
        ab_findings.append(_finding(
            "medium", "容量无定义：基准净 Sharpe 非正",
            "AUM→0 的无冲击基准 Sharpe ≤ 0，策略在零容量下已不盈利，容量曲线无意义。",
            f"alpha_beta.capacity.capacity_undefined_reason=base_sharpe_nonpositive, baseline_sharpe={base_sharpe}",
            "先把基准（扣成本）净收益做正，再讨论容量上界。"))
    if neu and not neu_reliable:
        ab_findings.append(_finding(
            "low", "统计中性化阶梯自由度不足",
            "PCA 中性化阶梯仅作压力测试上界，不作充分判据；当前自由度可靠性偏低。",
            f"alpha_beta.statistical_neutralization.reliable=false, pca_collapse_ratio={_num(neu.get('pca_collapse_ratio'))}",
            "增大股票池 / 缩小因子维度，提升每截面有效样本。"))
    ab_score = 60
    if pa_ok:
        ab_score += 8
    if alpha_sig:
        ab_score += 15
    if pseudo:
        ab_score -= 15
    if leverage:
        ab_score -= 8
    if beta_dom:
        ab_score -= 8
    if cap_ok and cap_range:
        ab_score += 8
    advisors.append({
        "id": "alpha_beta_advisor", "name": "Alpha/Beta 与容量 Advisor", "role": "真 alpha vs beta、容量与统计风险",
        "score": _clip(ab_score), "verdict": _verdict(_clip(ab_score), has_blocker=pa_ok and pseudo and leverage and beta_dom),
        "summary": (
            (f"残差 alpha {'显著' if alpha_sig else '不显著'}，beta 解释方差 {round(beta_var * 100, 1) if beta_var is not None else '—'}%"
             + ("，疑似伪 alpha。" if pseudo else "。")) if pa_ok else "未提供 alpha/beta 归因产物。"),
        "findings": ab_findings,
    })

    # 5) 执行可执行性、成本与稳健性 ------------------------------------------
    exec_findings: list[dict] = []
    best_row = _best_portfolio_row(portfolio)
    net = _num(best_row.get("net_realized_mean"))
    turnover = _num(best_row.get("mean_turnover"))
    eff = _num(best_row.get("mean_eff_holdings"))
    tape_count = len((trade_tape or {}).get("tapes") or [])
    sub = alpha_beta.get("subinterval_stability") or {}
    sign_cons = sub.get("sign_consistency")
    cost = alpha_beta.get("cost_sensitivity") or {}
    add_check("交易序列已还原", "pass" if tape_count else "watch", f"trade_tape.tapes={tape_count}")
    add_check("净收益使用实际换手成本口径（net_realized）", "pass" if best_row else "watch",
              f"portfolio.comparison[best].net_realized_mean={net}（scheme={best_row.get('scheme')}）" if best_row else "portfolio 缺失")
    add_check("子区间方向一致", "pass" if sign_cons is True else ("watch" if sub.get("available") else "watch"), f"alpha_beta.subinterval_stability.sign_consistency={sign_cons}")
    if net is not None and abs(net) < 1e-4:
        exec_findings.append(_finding(
            "medium", "扣成本后净收益接近零", "交易成本、滑点与冲击会进一步压缩分钟线信号。",
            f"portfolio.comparison[best].net_realized_mean={net:.6f}", "做成本敏感性分析，并在运行摘要标注成本假设。"))
    if turnover is not None and turnover > 0.8:
        exec_findings.append(_finding(
            "medium", "组合换手偏高", "高换手策略更易在真实撮合中退化。",
            f"portfolio.comparison[best].mean_turnover={turnover:.3f}", "加 turnover cap 或持仓延续惩罚，优先保留低换手 Pareto 组合。"))
    if eff is not None and eff < 8:
        exec_findings.append(_finding(
            "medium", "有效持仓数偏低", "少数股票主导会降低横截面策略稳定性。",
            f"portfolio.comparison[best].mean_eff_holdings={eff:.2f}", "提高最小持仓数或在交易明细标注集中度风险。"))
    if sub.get("available") and sign_cons is False:
        exec_findings.append(_finding(
            "medium", "子区间方向不一致", "因子在 research 段子区间上方向翻转，稳定性存疑。",
            f"alpha_beta.subinterval_stability.sign_consistency=false, weakest={_num(sub.get('weakest_segment_ic'))}",
            "检查信号是否依赖单一时段；扩大样本或剔除不稳定成分。"))
    exec_score = 55
    if best_row:
        exec_score += 15
    if tape_count:
        exec_score += 10
    if net is not None and net > 0:
        exec_score += 10
    if turnover is not None and turnover > 0.8:
        exec_score -= 10
    if eff is not None and eff < 8:
        exec_score -= 10
    if sub.get("available") and sign_cons is False:
        exec_score -= 10
    advisors.append({
        "id": "execution_advisor", "name": "执行与稳健性 Advisor", "role": "可执行性、成本、换手、集中度与子区间稳定性",
        "score": _clip(exec_score), "verdict": _verdict(_clip(exec_score)),
        "summary": (f"最佳赋权 {best_row.get('scheme', '—')}，净日收益 {net if net is not None else '—'}，交易序列 {tape_count} 套。") if (best_row or tape_count) else "未提供组合 / 交易产物。",
        "findings": exec_findings,
    })

    # 6) Agent 流程与可追溯性（含过程自审）-----------------------------------
    agent_findings: list[dict] = []
    disc_summary = discovery.get("summary") or {}
    n_accepted = int(disc_summary.get("n_accepted") or 0)
    n_sealed = int(disc_summary.get("primary_metric_sealed_validated") or disc_summary.get("n_sealed_validated") or 0)
    front = factor_combo.get("pareto_front") or []
    cc_available = bool(candidate_comparison.get("available"))
    summary = event_audit_summary(event_audit)
    process_audit = _process_audit(summary) if summary else None
    total_events = int(summary.get("total_events") or 0)
    reasoning_blocks = int(summary.get("reasoning_blocks") or 0)
    artifact_events = int(summary.get("artifact_events") or 0)
    bad_events = int(summary.get("bad_events") or 0)
    max_gap = _num(summary.get("max_gap_seconds"))
    add_check("发现循环已记录接受/拒绝", "pass" if discovery else "watch", f"discovery.summary.n_accepted={n_accepted}")
    add_check("sealed 封闭段评估已隔离", "pass" if n_sealed > 0 else "watch", f"discovery.summary.sealed_validated={n_sealed}")
    add_check("GRPO/Pareto 组合前沿已生成", "pass" if front else "watch", f"factor_combo.pareto_front={len(front)}")
    add_check("候选对比已生成", "pass" if cc_available else "watch", f"candidate_comparison.available={cc_available}")
    if summary:
        add_check("Agent 事件流可审计", "pass" if total_events >= 12 and reasoning_blocks >= 8 else "watch",
                  f"events.total_events={total_events}, reasoning_blocks={reasoning_blocks}, phases={summary.get('phase_count')}")
        add_check("事件流含产物锚点", "pass" if artifact_events >= 5 else "watch", f"events.artifact_events={artifact_events}")
        if max_gap is not None:
            add_check("事件流静默间隔可解释", "pass" if max_gap <= 120 else "watch",
                      f"events.max_gap_seconds={max_gap:.0f}, after_seq={summary.get('max_gap_after_seq')}")
    if discovery and n_accepted == 0:
        agent_findings.append(_finding(
            "low", "LLM 候选未被机械门控接受", "不是失败：说明系统没有为了好看而放松门控；但需继续扩展候选空间。",
            "discovery.summary.n_accepted=0", "把拒绝原因聚类后回灌到 proposer 的下一轮提示。"))
    if factor_combo and not front:
        agent_findings.append(_finding(
            "medium", "未形成 Pareto 组合前沿", "组合搜索没有给出可比较的多目标候选。",
            "factor_combo.pareto_front 为空", "检查搜索预算、因子池上限与 reward_mode，必要时启用 both 对比。"))
    if summary and (total_events < 12 or reasoning_blocks < 8):
        agent_findings.append(_finding(
            "medium", "过程推理覆盖不足", "商用审计需要追溯关键阶段为什么执行、调用了什么方法、产物来自哪里；当前推理块偏少。",
            f"events.reasoning_blocks={reasoning_blocks}, total_events={total_events}", "为关键阶段补齐 thinking/detail，UI 默认保留可复制审计轨迹。"))
    if summary and artifact_events < 5:
        agent_findings.append(_finding(
            "medium", "事件流产物锚点偏少", "用户需从过程时间线直接跳到数据质量、单因子、组合、交易、Advisor 等核心证据。",
            f"events.artifact_events={artifact_events}", "为核心阶段补充 artifact ref。"))
    if summary and bad_events:
        agent_findings.append(_finding(
            "medium", "事件流包含失败级事件", "存在 bad 级别事件，虽最终产物可能已容错，仍需在发布前解释影响范围。",
            f"events.bad_events={bad_events}", "在评审备忘录逐条标注失败事件是否影响最终结论。"))
    if summary and max_gap is not None and max_gap > 120:
        agent_findings.append(_finding(
            "medium", "过程存在长时间静默", "事件流出现超过 120s 无新事件的间隔；长步骤可以存在，但需 heartbeat 或阶段内进度避免误判卡死。",
            f"events.max_gap_seconds={max_gap:.0f}, after_phase={summary.get('max_gap_after_phase')}",
            "为耗时评估 / LLM / 组合搜索阶段补充进度事件。"))
    agent_score = 60 + (10 if n_accepted else 0) + (15 if n_sealed else 0) + (10 if front else -8) + (5 if cc_available else 0)
    if summary:
        agent_score += 8 if (total_events >= 12 and reasoning_blocks >= 8) else -35
        agent_score += 7 if artifact_events >= 5 else -12
        if bad_events:
            agent_score -= 8
        if max_gap is not None and max_gap > 120:
            agent_score -= 30
    advisors.append({
        "id": "agent_advisor", "name": "Agent 流程 Advisor", "role": "LLM/搜索流程、sealed 边界、组合发现与过程可追溯性",
        "score": _clip(agent_score), "verdict": _verdict(_clip(agent_score)),
        "summary": (
            f"接受因子 {n_accepted} 个，sealed 通过 {n_sealed} 个，Pareto 前沿 {len(front)} 个"
            + (f"，事件 {total_events} 条 / 推理块 {reasoning_blocks} 个。" if summary else "。")),
        "findings": agent_findings,
    })

    # 汇总 -------------------------------------------------------------------
    all_findings = [f for a in advisors for f in a.get("findings", [])]
    blockers = [f for f in all_findings if f.get("severity") == "high"]
    score = round(sum(int(a["score"]) for a in advisors) / max(1, len(advisors)), 1)
    overall_verdict = "fail" if blockers else ("watch" if any(a["verdict"] != "pass" for a in advisors) else "pass")
    next_actions = list(dict.fromkeys(f["action"] for f in all_findings if f.get("severity") in ("high", "medium")))[:6]

    review = {
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "method": "deterministic_cross_review",
        "overall": {
            "verdict": overall_verdict,
            "score": score,
            "summary": (
                "存在高优先级阻断项，当前仅可作为研究运行。" if blockers else
                "无高优先级阻断项，但仍需按 advisor 建议补足商用验证。" if overall_verdict == "watch" else
                "核心证据链完整，可进入下一轮更严格的生产化验证。"),
            "blocking_issues": blockers,
        },
        "advisors": advisors,
        "checklist": checklist,
        "next_actions": next_actions,
        "evidence_refs": [
            *( ["manifest"] if manifest else [] ),
            *( ["data_quality"] if data_quality else [] ),
            *( ["single_factor"] if single_factor else [] ),
            *( ["significance"] if significance else [] ),
            *( ["governance"] if governance else [] ),
            *( ["alpha_beta"] if alpha_beta else [] ),
            *( ["scorecard"] if scorecard else [] ),
            *( ["portfolio"] if portfolio else [] ),
            *( ["candidate_comparison"] if candidate_comparison else [] ),
            *( ["discovery"] if discovery else [] ),
            *( ["factor_combo"] if factor_combo else [] ),
            *( ["trade_tape"] if trade_tape else [] ),
            *( ["dossier_report"] if dossier_report else [] ),
            *( ["events"] if summary else [] ),
        ],
        "caveat": "Advisor 交叉评审只复核已生成证据，不替代 sealed/OOS/实盘仿真；不翻转机械门控；无实测值时不补造结论。",
    }
    if process_audit:
        review["process_audit"] = process_audit
    return review


# ---------------------------------------------------------------------------
# 可选 LLM 深化（双轨；不可用时回退确定性叙事）
# ---------------------------------------------------------------------------

def _deterministic_narrative(review: dict) -> str:
    overall = review.get("overall") or {}
    label = {"pass": "通过", "watch": "观察", "fail": "阻断"}.get(overall.get("verdict"), overall.get("verdict"))
    lines = [f"总体裁决：{label} · {overall.get('score')}/100。{overall.get('summary', '')}"]
    for a in review.get("advisors") or []:
        v = {"pass": "通过", "watch": "观察", "fail": "阻断"}.get(a.get("verdict"), a.get("verdict"))
        lines.append(f"- {a.get('name')}（{v} · {a.get('score')}/100）：{a.get('summary', '')}")
    acts = review.get("next_actions") or []
    if acts:
        lines.append("优先行动：" + "；".join(acts[:3]))
    return "\n".join(lines)


def deepen_review_memo(review: dict, *, provider: str = "claude_cli", model: str | None = None) -> dict:
    """可选 LLM 深化：把确定性评审压成一段面向 PM/leader 的叙事。

    走双轨 llm（缓存/实跑），不可用或失败时回退确定性叙事；返回 {source, narrative}。
    绝不引入评审之外的新数字（提示词要求只总结，不补造）。
    """
    fallback = {"source": "deterministic", "narrative": _deterministic_narrative(review)}
    try:
        from alphaforge.kernel import llm as _llm
    except Exception:  # noqa: BLE001
        return fallback
    overall = review.get("overall") or {}
    advisor_lines = "\n".join(
        f"- {a.get('name')}（{a.get('verdict')} {a.get('score')}/100）：{a.get('summary', '')}"
        + ("；问题：" + "；".join(f"[{f.get('severity')}] {f.get('title')}" for f in (a.get('findings') or [])) if a.get('findings') else "")
        for a in review.get("advisors") or []
    )
    blockers = review.get("overall", {}).get("blocking_issues") or []
    blocker_lines = "；".join(f"{f.get('title')}（证据 {f.get('evidence')}）" for f in blockers) or "无"
    system = (
        "你是量化交易研究的合规复核者。只依据给定的确定性评审结果做总结，"
        "不得引入任何新数字、不得推翻机械门控、不得给投资建议。中文，简洁，不超过 180 字。"
    )
    prompt = (
        f"总体：{overall.get('verdict')} {overall.get('score')}/100。\n"
        f"各 advisor：\n{advisor_lines}\n阻断项：{blocker_lines}\n"
        "请用一段话向 PM/leader 说明：当前可投资性结论、最关键的 1-2 个阻断/风险、以及下一步该做什么。"
    )
    try:
        text = _llm.complete(prompt, system, provider, model or "", timeout=45)
    except Exception:  # noqa: BLE001
        return fallback
    if not text or not str(text).strip():
        return fallback
    return {"source": "llm", "narrative": str(text).strip()}
