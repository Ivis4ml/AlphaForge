"""解释助手（用户友好）：回答"这是什么意思 / 这一步在做什么"。

双轨：优先用 LLM（claude_cli，经 B-3 缓存，可复现），不可用则回退内置术语表。
系统里术语多（IC/NW/DSR/GRPO/Pareto/涨停禁买…），给非专业用户一个随时可问的助教。
"""

from __future__ import annotations

from alphaforge.kernel import llm

# 内置术语表（离线兜底；命中即返回，无需 LLM）
GLOSSARY: dict[str, str] = {
    "ic": "IC（信息系数）是因子值与未来收益的相关性。RankIC 用秩相关（Spearman），对异常值稳健；|IC| 越大、越稳定，因子预测力越强。",
    "rankic": "RankIC 是因子排名与未来收益排名的 Spearman 相关，衡量「因子排序能不能预测收益排序」，比 Pearson IC 对极端值更稳健。",
    "icir": "ICIR = IC 均值 / IC 标准差，衡量因子预测力的稳定性（信息比）。越高表示 IC 越稳定为正或为负。",
    "newey": "Newey-West（HAC）是对存在自相关的时间序列做的稳健 t 检验。分钟线日度 IC 有自相关，朴素 t 会高估显著性，NW 校正后更诚实。",
    "nw": "Newey-West（HAC）t 值：对有自相关的 IC 序列做稳健显著性校正。|t|≥1.96 约对应 5% 显著。",
    "fama": "Fama-MacBeth：逐日把次日收益对标准化因子做截面回归，得到逐日斜率序列，再对斜率序列做 t 检验，是因子定价能力的标准回归检验。",
    "dsr": "DSR（紧缩夏普）：在做了很多次试验后，对夏普比率做紧缩，扣除「多试几次总能撞上好结果」的选择性偏差；≥0.95 才算可信。",
    "fdr": "FDR（错误发现率，Benjamini-Hochberg）：同时检验很多因子时控制假阳性比例的方法，比单因子 t 检验更稳。",
    "pbo": "PBO（回测过拟合概率）：用样本内最优组合在样本外的排名估计过拟合程度，越低越好。",
    "grpo": "GRPO 群体组合搜索：派多个视角的子代理并行找多因子组合，各自回测/显著性多目标打分，用组内相对优势引导反思，循环逼近更优组合（借鉴 GRPO 的组内相对优势思想）。",
    "nsga": "NSGA-II：多目标优化里的非支配排序 + 拥挤度，用来在「净收益/样本外 IC/显著性/回撤/换手」等多个目标上找互不支配的 Pareto 前沿。",
    "pareto": "Pareto 前沿：在多个目标上「无法在不牺牲其它目标的前提下再改进」的那组解。没有唯一最优，前沿给出可投资性的取舍面。",
    "neutral": "中性化：把因子对市值/流动性等风格代理做横截面回归取残差，剔除风格 beta，保留因子独立的 alpha。",
    "walk": "purged walk-forward：滚动的样本外检验，train 与 test 之间留隔离带（embargo），切断次日标签跨切点的泄漏，比单一样本外窗口更可靠。",
    "sealed": "封闭测试（holdout）：一段在研究全程被物理隔离、永不参与选择的数据，最后只开启一次评估，用来检验因子是不是真的而非过拟合。",
    "turnover": "换手：相邻交易日持仓变化的比例。换手越高，交易成本越重，可能把毛收益吃光。",
    "涨停": "涨停禁买：股票涨停封板时买不进，这类票不进组合也不产生交易；卖出严格依赖买入成立。",
    "跌停": "跌停顺延：卖点遇跌停封板卖不出时，顺延到当日下一个可成交时点；仍不可成交记为未成交。",
    "net": "净收益：扣除佣金、印花税、滑点等交易成本后的可投资收益。系统以净收益为准，毛收益仅作参考。",
    "舆情": "舆情上下文：从财联社电报按题材聚合的情绪强度与趋势，作为分钟线因子研究的辅助先验信号，放在流程最前面。",
    "组合构建": "组合构建（GRPO）：在单因子之上，派多视角子代理并行搜索多因子组合，多目标 Pareto 取舍，挑出净收益/样本外/显著性/低回撤/低换手综合更好的组合。",
    "因子发现": "因子发现：用 LLM/离线编辑器提出带假设的新单因子，过五项机械门控，封闭段仅评一次，是组合构建的上游。",
}

_SYSTEM = (
    "你是 A 股分钟线因子研究系统的助教。用简洁、准确的中文解释概念或某一步在做什么，"
    "面向非专业用户但不失严谨。只依据给出的上下文与产物摘要作答，不编造数据或结论；"
    "若摘要中含具体数字，可直接引用这些数字解释其含义，但不得外推未给出的结论。回答控制在 3-6 句。"
)

# 视图路由键 -> 该视图相关的产物名（据此读当前运行的真实产物，注入解释上下文）
VIEW_TO_ARTIFACTS: dict[str, list[str]] = {
    "/factor-combo": ["factor_combo", "governance"],
    "/governance": ["governance"],
    "/factors": ["single_factor"],
    "/discovery": ["discovery"],
    "/backtest": ["portfolio"],
    "/": ["single_factor"],
    "/pipeline": ["single_factor", "factor_combo"],
}

_SUMMARY_MAX = 1600   # 产物摘要总长度硬上限，控制 prompt token


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.4f}" if abs(v) < 1 else f"{v:.2f}"
    return str(v)


def _summ_factor_combo(a: dict) -> str:
    lines = [f"[组合构建 factor_combo] 方法={a.get('method')} 候选总数={a.get('n_candidates_total')}"]
    for c in (a.get("pareto_front") or [])[:2]:
        obj = c.get("objectives") or {}
        sig = c.get("sig_level")
        lines.append(
            f"  组合 {'+'.join(c.get('factors', []))}：净OOS IC={_fmt(obj.get('net_oos_ic'))} "
            f"净Sharpe={_fmt(obj.get('net_sharpe'))} NW|t|={_fmt(obj.get('nw_t'))} "
            f"封闭IC={_fmt(c.get('sealed_ic'))} 显著性={sig} 结论={(c.get('critique') or {}).get('verdict')}")
    return "\n".join(lines)


def _summ_governance(a: dict) -> str:
    fdr = a.get("fdr") or {}
    lines = [f"[治理 governance] FDR alpha={fdr.get('alpha')} 检验数={fdr.get('n')} 拒绝(显著)数={fdr.get('n_significant')}"]
    for t in (fdr.get("tstats") or [])[:3]:
        lines.append(f"  {t.get('factor_id')}: IC t={_fmt(t.get('ic_tstat'))} p={_fmt(t.get('p_value'))}")
    nl = a.get("no_lookahead") or {}
    lines.append(f"  无未来函数全过={nl.get('all_pass')}  全局试验数={a.get('n_trials_global')}")
    return "\n".join(lines)


def _summ_single_factor(a: dict) -> str:
    lines = ["[单因子 single_factor] 按 |IC| 排名前 3："]
    for r in (a.get("ranking") or [])[:3]:
        lines.append(f"  {r.get('factor_id')}: RankIC={_fmt(r.get('rank_ic'))} ICIR={_fmt(r.get('icir'))}")
    return "\n".join(lines)


def _summ_discovery(a: dict) -> str:
    s = a.get("summary") or {}
    return (f"[因子发现 discovery] 试验={s.get('n_trials')} 接受={s.get('n_accepted')} "
            f"封闭验证={s.get('primary_metric_sealed_validated')}")


def _summ_portfolio(a: dict) -> str:
    rows = a.get("comparison") or []
    rk = next((r for r in rows if r.get("scheme") == "rank"), rows[0] if rows else {})
    return (f"[组合 portfolio] rank 方案：净日收益(realized)={_fmt(rk.get('net_realized_mean'))} "
            f"平均换手={_fmt(rk.get('mean_turnover'))} 有效持仓={_fmt(rk.get('mean_eff_holdings'))}")


_SUMMARIZERS = {
    "factor_combo": _summ_factor_combo, "governance": _summ_governance,
    "single_factor": _summ_single_factor, "discovery": _summ_discovery, "portfolio": _summ_portfolio,
}


def summarize_artifacts(run_id: str, view: str = "") -> str:
    """读取当前运行与所看视图对应的真实产物，裁剪成简短中文摘要供解释层引用（控制 token）。

    任何读取失败/缺字段都静默跳过，run_id 为空直接返回空串；摘要硬截断到约 1600 字符。
    """
    if not run_id:
        return ""
    from alphaforge.kernel.runtime.artifacts import read_artifact
    names = VIEW_TO_ARTIFACTS.get(view or "", [])
    parts: list[str] = []
    for name in names:
        try:
            a = read_artifact(run_id, name)
            if not isinstance(a, dict) or a.get("error"):
                continue
            fn = _SUMMARIZERS.get(name)
            if fn:
                s = fn(a)
                if s:
                    parts.append(s)
        except Exception:  # noqa: BLE001
            continue
    out = "\n".join(parts)
    return out[:_SUMMARY_MAX] + ("…" if len(out) > _SUMMARY_MAX else "")


def _glossary_lookup(question: str) -> str | None:
    q = question.lower()
    for key, ans in GLOSSARY.items():
        if key in q:
            return ans
    return None


def explain(question: str, context: str = "", provider: str = "claude_cli", model: str = "",
            artifact_summary: str = "") -> dict:
    """回答用户的"这是什么/这一步在做什么"。返回 {answer, source}。

    artifact_summary：当前运行真实产物的简短摘要（summarize_artifacts 产物）。提供时注入 prompt，
    使助手能结合"这个组合为什么显著/这个数字代表什么"等具体上下文作答；为空时退化为纯术语解释。
    """
    summary_block = f"\n当前运行的真实产物摘要（请据此作答，引用其中数字，不要编造）：\n{artifact_summary}\n" if artifact_summary else ""
    prompt = (f"用户问题：{question}\n"
              f"{summary_block}\n"
              f"当前界面上下文（供参考，可能为空）：\n{context or '（无）'}\n\n"
              "请解释。若问题涉及系统专有名词，用通俗语言说明它在本系统中的含义与作用；"
              "若产物摘要含相关数字，结合数字解释其意义。")
    text = llm.complete(prompt, _SYSTEM, provider, model, timeout=45)
    if text and text.strip():
        return {"answer": text.strip(), "source": "llm"}
    g = _glossary_lookup(question)
    if g:
        return {"answer": g, "source": "glossary"}
    return {"answer": "可以问我具体的名词（如 IC、Newey-West、DSR、GRPO、Pareto、净收益、涨停禁买）或某一步在做什么，我来解释。",
            "source": "fallback"}
