"""ReAct 量化研究智能体（自主循环，非固定流水线）。

调度器（LLM 或离线策略）在 thought → action → observation 循环中，自主决定下一步调用哪个
"子代理"工具，观察真实结果后再决策，最终给出主判断与下一步建议——像一个研究员团队，
每步产出中间产物，而不是黑盒地喊买卖。

工具（子代理）：
  audit          数据审计（DataAgent）
  propose_factors 候选因子生成（FactorAgent）
  test_factors   因子前向 IC / 分层测试（FactorAgent）
  draft_strategy 策略草案（StrategyAgent）
  backtest       日内回测 + 手续费压力（BacktestAgent）
  assess_risk    风控判断（RiskAgent）
  finalize       主判断与建议（ChiefAgent / ReportAgent）

LLM 不可用或输出异常时，自动回退到确定性顺序策略，保证可运行、可复现。
"""

from __future__ import annotations

import datetime as _dt
import json

import pandas as pd

from alphaforge.config import AppConfig
from alphaforge.core.state import intraday
from alphaforge.core.utils import get_logger
from alphaforge.kernel import io as events
from alphaforge.kernel import llm
from alphaforge.kernel.runtime.artifacts import RUNS_DIR, RunWriter, read_artifact

log = get_logger("alphaforge.kernel.runtime.react")

HORIZONS = [1, 2, 4]

# 工具元数据：name -> (子代理标签, 一句话说明, 所产 section 名)
TOOLS = {
    "audit": ("DataAgent", "审计该股分钟数据：字段、缺失、放量尖峰、时段、涨跌停临近", "data_audit"),
    "propose_factors": ("FactorAgent", "生成日内候选因子（动量/量比/VWAP 偏离/振幅/放量反转）", "factors"),
    "test_factors": ("FactorAgent", "对每个因子计算 N 个 bar 前向 RankIC 与分层收益差", "factor_tests"),
    "draft_strategy": ("StrategyAgent", "据最强因子构造入场/方向/持有/止损规则草案", "strategy"),
    "backtest": ("BacktestAgent", "日内非重叠回测并做手续费压力测试", "backtest"),
    "assess_risk": ("RiskAgent", "给出手续费敏感性/集中度/单票等风控判断", "risk"),
    "validate_universe": ("UniverseAgent", "在样本股票池上做横截面稳健性验证（同因子同策略多股复算）", "cross_section"),
    "find_factor_combination": ("SwarmAgent", "派多视角子代理并行找多因子组合（GRPO 群体搜索：多目标 Pareto + 反思 loop，横截面）", "factor_combo"),
    "finalize": ("ChiefAgent", "综合给出主判断、优缺点与下一步建议", "report"),
}
# 离线确定性顺序不含 find_factor_combination（重型横截面 swarm，由 LLM planner 按需派遣）。
OFFLINE_SEQUENCE = ["audit", "propose_factors", "test_factors", "draft_strategy", "backtest",
                    "assess_risk", "validate_universe", "finalize"]
_PARTIAL_REPORT = {"verdict": "研究进行中…", "verdict_level": "info", "strengths": [], "risks": [], "next_steps": []}

EDITOR_SYSTEM = (
    "你是量化研究 Agent 的调度器（ReAct 模式）。每一步只输出一个 JSON 对象："
    '{"thought":"你的简短推理","action":"工具名","action_input":{}}。'
    "action 必须取自给定工具列表。看到 observation 后再决定下一步；信息足够时 action 用 finalize。"
    "不要输出 JSON 以外的任何文字。"
)


# ---- 数据加载（适配 providers.data.build_panel，单标的限定）----
def _load_symbol_bars(cfg: AppConfig, symbol: str, start: str, end: str) -> tuple[pd.DataFrame | None, list[str]]:
    """用 build_panel 加载单只股票在 [start, end] 的分钟 bar，返回 (raw_bars, available_dates)。

    与源实现的 read_minute_range(cfg.data, dates, [symbol]) 等价：providers 已吸收市场差异、
    产出满足稳定契约的面板，这里限定到单一标的并取 intraday 原语所需的 OHLCV/量额列。
    """
    from alphaforge.providers.data.panel import build_panel

    panel, _ = build_panel(cfg, start, end, symbols=[symbol])
    if panel is None or panel.empty:
        return None, []
    sub = panel[panel["symbol"].astype(str) == str(symbol)]
    if sub.empty:
        return None, []
    dates = sorted(sub["trade_date"].astype(str).unique().tolist())
    cols = ["trade_date", "minute", "open", "high", "low", "close", "volume", "amount"]
    raw = sub[[c for c in cols if c in sub.columns]].copy()
    return raw, dates


# ---- 工具的纯计算（带前置依赖自动补齐，保证 LLM 乱序也不破坏正确性）----
def _ensure_audit(st: dict) -> None:
    if "data_audit" not in st["sections"]:
        st["sections"]["data_audit"] = intraday.audit(st["df"])


def _ensure_factors(st: dict) -> None:
    if "factors" not in st["sections"]:
        st["factors"] = list(intraday.FACTOR_DEFS.keys())
        st["sections"]["factors"] = {"factors": [
            {"name": k, "desc": v[0], "mechanism": v[1]} for k, v in intraday.FACTOR_DEFS.items()]}


def _ensure_tests(st: dict) -> None:
    _ensure_factors(st)
    if "factor_tests" not in st["sections"]:
        tests = intraday.test_factors(st["df"], st["factors"], HORIZONS, st["resolution"])
        best = intraday.pick_best(tests)
        st["best"] = best
        st["sections"]["factor_tests"] = {"tests": tests, "best": best}


def _ensure_strategy(st: dict) -> None:
    _ensure_tests(st)
    if "strategy" not in st["sections"]:
        if not st.get("best"):
            st["sections"]["strategy"] = {"error": "无有效因子，无法构造策略。"}
        else:
            rules = intraday.draft_strategy(st["best"], st["df"])
            ov = st.get("strategy_overrides") or {}
            if ov.get("direction") in ("momentum", "reversal"):
                rules["direction"] = ov["direction"]
                rules["side_rule"] = ("z>0 顺势做多、z<0 顺势做空" if ov["direction"] == "momentum"
                                      else "z>0 反向做空、z<0 反向做多")
            if isinstance(ov.get("z_threshold"), (int, float)):
                rules["z_threshold"] = float(ov["z_threshold"])
                rules["entry"] = f"标准化 {rules['signal_factor']} 的 |z| > {rules['z_threshold']}"
            if isinstance(ov.get("horizon_bars"), int) and ov["horizon_bars"] > 0:
                rules["horizon_bars"] = ov["horizon_bars"]
                rules["hold"] = f"持有 {ov['horizon_bars']} 个 bar 后平仓"
            st["sections"]["strategy"] = rules


def _ensure_backtest(st: dict) -> None:
    _ensure_strategy(st)
    if "backtest" not in st["sections"]:
        rules = st["sections"]["strategy"]
        st["sections"]["backtest"] = (intraday.backtest(st["df"], rules)
                                      if "error" not in rules else {"n_trades": 0, "note": "无策略可回测。"})


def _ensure_risk(st: dict) -> None:
    _ensure_backtest(st)
    if "risk" not in st["sections"]:
        st["sections"]["risk"] = intraday.assess_risk(st["sections"]["backtest"], st["sections"].get("data_audit", {}))


def _select_pool(cfg: AppConfig, target: str, dates: list[str], n: int = 24) -> list[str]:
    """轻量样本股票池：从面板可用标的中确定性抽样，含目标股（避免幸存者/前视偏差，顾问 I-6）。

    源实现用【上市/退市日期】框定区间内真实存在的股票；这里借 build_panel 的自动选池（已据上市天数、
    风险标记、流动性筛池，吸收了市场差异），取区间内有数据的标的后确定性抽样。"""
    syms: list[str] = []
    try:
        from alphaforge.providers.data.panel import build_panel

        start, end = dates[0], dates[-1]
        panel, _ = build_panel(cfg, start, end, symbols=None)
        if panel is not None and not panel.empty:
            syms = sorted(panel["symbol"].astype(str).unique().tolist())
    except Exception:  # noqa: BLE001
        syms = []
    want = n * 2
    if len(syms) > want:
        step = max(1, len(syms) // want)
        syms = syms[::step]
    out = [target] + [s for s in syms if s != target]
    return out[: want + 1]


def _ensure_cross_section(st: dict) -> None:
    _ensure_strategy(st)
    if "cross_section" in st["sections"]:
        return
    best, strat = st.get("best"), st["sections"].get("strategy", {})
    if not best or "error" in strat:
        st["sections"]["cross_section"] = {"available": False, "note": "无有效因子/策略，跳过横截面验证。", "stocks": []}
        return
    cfg, symbol, dates = st["cfg"], st["symbol"], st["dates"]
    pool = _select_pool(cfg, symbol, dates, n=24)
    f, h = best["factor"], best["horizon_bars"]
    ref_sign = 1 if (best.get("ic") or 0) >= 0 else -1
    rows: list[dict] = []
    raw = None
    try:
        from alphaforge.providers.data.panel import build_panel

        raw, _ = build_panel(cfg, dates[0], dates[-1], symbols=pool)
    except Exception:  # noqa: BLE001
        raw = None
    if raw is not None and not raw.empty:
        for sym, sub in raw.groupby("symbol", sort=False):
            if len(sub) < 100:
                continue
            df = intraday.forward_returns(intraday.prepare(sub), [h])
            ic = intraday.single_factor_ic(df, f, h, st["resolution"])
            bt = intraday.backtest(df, strat)
            fee3 = next((x["tradable"] for x in bt.get("fee_stress", []) if abs(x["fee"] - 0.0003) < 1e-9), None)
            rows.append({"symbol": sym, "ic": ic, "n_trades": bt.get("n_trades", 0),
                         "win_rate": bt.get("win_rate"), "gross_mean_return": bt.get("gross_mean_return"),
                         "fee3_tradable": fee3})
            if len(rows) >= 24:
                break
    st["sections"]["cross_section"] = intraday.cross_section_agg(rows, ref_sign, f, best.get("horizon", ""))


def _ensure_factor_combo(st: dict) -> None:
    """派 swarm 子代理在横截面上做 GRPO 群体组合搜索（该 swarm 的就 swarm）。

    单票 ReAct 在此"放大"到横截面：选样本池→建面板→各基因子标准化→GRPO 群体组合搜索
    （多视角并行 proposer + 多目标 Pareto + 反思 loop + 封闭段仅评一次）。
    """
    if "factor_combo" in st["sections"]:
        return
    cfg, symbol, dates = st["cfg"], st["symbol"], st["dates"]
    try:
        from alphaforge.core.factors.library import build_default_registry, compute_factor_matrix
        from alphaforge.core.factors.normalize import standardize_cross_section
        from alphaforge.kernel.search.group_search import run_group_search
        from alphaforge.providers.data.panel import build_panel

        pool = _select_pool(cfg, symbol, dates, n=24)
        panel, _ = build_panel(cfg, dates[0], dates[-1], symbols=pool)
        reg = build_default_registry()
        fm, _ = compute_factor_matrix(panel, reg)
        for fid in reg.ids():
            fm[fid + "_z"] = standardize_cross_section(fm, fid)
        rb, rs = cfg.representative_combo
        out = run_group_search(fm, reg, cfg, rb, rs, max_rounds=2, per_lens=2, n_lenses=4,
                               use_llm=st.get("use_llm", False), model=st.get("model", ""))
        st["sections"]["factor_combo"] = out
    except Exception as e:  # noqa: BLE001
        st["sections"]["factor_combo"] = {"error": str(e), "pareto_front": [],
                                          "note": "横截面组合搜索失败（数据/池不足）。"}


def _run_tool(action: str, st: dict) -> tuple[dict, str]:
    """执行工具，返回 (observation, section_name)。"""
    sec = TOOLS[action][2]
    if action == "audit":
        _ensure_audit(st)
    elif action == "propose_factors":
        _ensure_factors(st)
    elif action == "test_factors":
        _ensure_tests(st)
    elif action == "draft_strategy":
        _ensure_strategy(st)
    elif action == "backtest":
        _ensure_backtest(st)
    elif action == "assess_risk":
        _ensure_risk(st)
    elif action == "validate_universe":
        _ensure_cross_section(st)
    elif action == "find_factor_combination":
        _ensure_factor_combo(st)
    elif action == "finalize":
        _ensure_risk(st)
        st["sections"]["report"] = _chief(st)
        sec = "report"
    return st["sections"].get(sec, {}), sec


def _obs_summary(action: str, obs: dict) -> str:
    """把 observation 压成一句话，供 LLM 续推与时间线展示。"""
    if action == "audit":
        return f"{obs.get('n_bars')} bar / {obs.get('n_days')} 天，缺失约 {obs.get('missing_rate')}，放量尖峰 {obs.get('volume_spike_bars')} 个"
    if action == "propose_factors":
        return f"生成 {len(obs.get('factors', []))} 个候选日内因子"
    if action == "test_factors":
        b = obs.get("best")
        return (f"最强因子 {b['factor']}@{b['horizon']} IC={b['ic']}（{'动量' if (b['ic'] or 0)>=0 else '反转'}）"
                if b else "未得到有效因子")
    if action == "draft_strategy":
        return f"策略方向 {obs.get('direction')}，因子 {obs.get('signal_factor')}，持有 {obs.get('horizon')}"
    if action == "backtest":
        if obs.get("n_trades", 0) == 0:
            return obs.get("note", "无信号")
        f3 = next((x for x in obs.get("fee_stress", []) if abs(x["fee"] - 0.0003) < 1e-9), None)
        return (f"{obs['n_trades']} 笔，胜率 {obs['win_rate']}, 毛均收益 {obs['gross_mean_return']}, "
                f"3bp 后{'仍正' if (f3 and f3['tradable']) else '转负'}")
    if action == "assess_risk":
        return f"{len(obs.get('flags', []))} 条风控提示，手续费{'敏感' if obs.get('fee_sensitive') else '可控'}"
    if action == "validate_universe":
        if not obs.get("available"):
            return obs.get("note", "横截面验证跳过")
        return (f"{obs['n_stocks']} 股复算：均值 IC {obs['mean_ic']}，同向占比 "
                f"{int(obs['pct_same_sign'] * 100)}%，{'横截面稳健' if obs.get('robust') else '横截面欠稳健'}")
    if action == "find_factor_combination":
        pf = obs.get("pareto_front") or []
        if obs.get("error") or not pf:
            return obs.get("note", "组合搜索无结果")
        top = pf[0]
        return (f"群体搜索得 Pareto 前沿 {len(pf)} 个组合；最优 {'+'.join(top.get('factors', []))} "
                f"净Sharpe {top['objectives'].get('net_sharpe')}、封闭 IC {top.get('sealed_ic')}")
    if action == "finalize":
        return obs.get("verdict", "已定稿")
    return "完成"


def _offline_thought(action: str, st: dict) -> str:
    if action == "audit":
        return "先核实数据可用性与噪声来源，再决定清洗口径。"
    if action == "propose_factors":
        return "围绕短动量、量价异动、VWAP 偏离与放量反转设计互补的候选因子。"
    if action == "test_factors":
        return "用多个前向 horizon 的 RankIC 与分层收益判断哪种效应更强（动量还是反转）。"
    if action == "draft_strategy":
        b = st.get("best")
        if b:
            return f"{b['factor']} 的 IC {'为正→走动量' if (b['ic'] or 0)>=0 else '为负→走反转'}，据此定方向与阈值。"
        return "据最强因子方向构造规则。"
    if action == "backtest":
        return "把规则落到非重叠交易上，并做手续费压力测试以判断可交易性。"
    if action == "assess_risk":
        return "高频日内对成本与流动性最敏感，重点检查手续费与收益集中度。"
    if action == "validate_universe":
        return "单票结论需横截面背书：在样本股票池上用同因子同策略复算，看方向是否普遍成立。"
    if action == "find_factor_combination":
        return "单因子常被成本吃掉，这里放大到横截面派多视角子代理并行找多因子组合，多目标 Pareto 取舍。"
    if action == "finalize":
        return "综合证据给出是否值得推进的判断与下一步路线。"
    return ""


def _chief(st: dict) -> dict:
    """主判断（ChiefAgent）：综合 IC / 回测 / 风控 / 横截面稳健性。"""
    best = st.get("best")
    bt = st["sections"].get("backtest", {})
    risk = st["sections"].get("risk", {})
    strat = st["sections"].get("strategy", {})
    cs = st["sections"].get("cross_section") or {}
    fee_sensitive = risk.get("fee_sensitive", True)
    has_signal = bt.get("n_trades", 0) > 0
    if not best or not has_signal:
        verdict, level = "未发现稳健的日内机会，不建议推进。", "bad"
    elif fee_sensitive:
        verdict, level = "有研究价值，但非生产级：逻辑可解释，然而对手续费/滑点高度敏感。", "warn"
    else:
        verdict, level = "有研究价值且对成本相对稳健，可进入更严格验证阶段。", "good"

    strengths = [
        f"逻辑可解释：{strat.get('mechanism', '价量结构')}（{strat.get('direction', '')}）",
        "信号简单、不依赖复杂模型，适合分钟线快速验证",
        "每步产出中间产物（审计/因子/回测/风控/横截面），便于复核",
    ]
    risks = list(risk.get("flags", []))
    next_steps = ["加入真实滑点与冲击成本模型", "区分上涨/震荡/下跌 regime 分别评估",
                  "检查收益是否集中在少数极端交易日", "做 walk-forward / 样本外滚动验证"]

    # 横截面稳健性介入主判断
    if cs.get("available"):
        if cs.get("robust"):
            strengths.append(
                f"横截面稳健：{cs['n_stocks']} 股中 {int(cs['pct_same_sign'] * 100)}% 方向一致，均值 IC {cs['mean_ic']}")
        else:
            risks.append(
                f"横截面欠稳健：仅 {int(cs['pct_same_sign'] * 100)}% 方向一致（{cs['n_stocks']} 股，均值 IC {cs['mean_ic']}），单票结论或过拟合")
            if level == "good":
                verdict = "单票有效但横截面欠稳健，需谨慎：" + verdict
                level = "warn"
    else:
        next_steps.insert(0, "扩展到股票池做横截面稳健性验证")

    # 对抗 critic（B-2）：用回测净收益 / 横截面一致性做对抗检验，作为主判断的独立制衡
    from alphaforge.kernel.subagents.critic import critique_factor
    fee_stress = bt.get("fee_stress") or []
    mid_net = fee_stress[len(fee_stress) // 2]["net_mean_return"] if fee_stress else None
    critique = critique_factor({
        "name": strat.get("factor") or best, "mechanism": strat.get("mechanism", ""),
        "gross_return": bt.get("gross_mean_return"), "net_return": mid_net,
        "n_periods": bt.get("n_trades"),
        "oos_sign_consistency": cs.get("pct_same_sign") if cs.get("available") else None,
    }, use_llm=False)
    if not critique["survives"] and level == "good":
        verdict = "对抗检验提示风险：" + verdict
        level = "warn"
    risks.extend(o["detail"] for o in critique["objections"] if o["severity"] == "high")

    return {"verdict": verdict, "verdict_level": level,
            "strengths": strengths, "risks": risks, "next_steps": next_steps,
            "critique": critique}


def _llm_decide(task: str, symbol: str, history: list[dict], provider: str, model: str,
                instruction: str = "") -> dict | None:
    tools_txt = "\n".join(f"- {n}（{TOOLS[n][0]}）：{TOOLS[n][1]}" for n in TOOLS)
    hist_txt = "\n".join(
        f"{i+1}. [{h['action']}] 思考：{h['thought']}｜观察：{h['observation']}" for i, h in enumerate(history)) or "（无）"
    done = ", ".join(h["action"] for h in history) or "（无）"
    note = (f"\n【用户追加指令（最高优先级，请据此调整后续动作）】：{instruction}\n" if instruction else "")
    prompt = (
        f"任务：{task}\n标的：{symbol}\n{note}\n可用工具：\n{tools_txt}\n\n"
        f"已执行步骤：\n{hist_txt}\n已用过的 action：{done}\n\n"
        "请决定下一步。只输出一个 JSON：{\"thought\":\"...\",\"action\":\"<工具名>\",\"action_input\":{}}。"
        "常规顺序：审计→造因子→测因子→定策略→回测→评风险→横截面验证(validate_universe)→finalize；信息足够即 finalize。"
        "draft_strategy 可在 action_input 传 {\"direction\":\"momentum|reversal\",\"z_threshold\":数,\"horizon_bars\":整数} 覆盖默认；"
        "若用户要求改参数/换方向，请调用 draft_strategy 传入对应 action_input，再 backtest。")
    text = llm.complete(prompt, EDITOR_SYSTEM, provider, model, timeout=90)
    if not text:
        return None
    t = text.strip()
    s, e = t.find("{"), t.rfind("}")
    if s < 0 or e <= s:
        return None
    try:
        obj = json.loads(t[s:e + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or obj.get("action") not in TOOLS:
        return None
    inp = obj.get("action_input")
    return {"thought": str(obj.get("thought", "")), "action": obj["action"],
            "input": inp if isinstance(inp, dict) else {}}


def run_react(cfg: AppConfig, symbol: str, task: str, start: str, end: str,
              run_id: str | None = None, use_llm: bool = True, model: str | None = None,
              max_steps: int = 9) -> str:
    import os

    run_id = run_id or f"react_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
    writer = RunWriter(run_id)
    sink = events.EventSink(RUNS_DIR / run_id / "events.jsonl")
    events.set_sink(sink)
    events.set_current_run(run_id)   # 绑定当前 run，使深层数据加载可协作式取消
    llm.set_llm_mode(os.environ.get("ALPHAFORGE_LLM_MODE", cfg.agent.llm_mode))   # 双轨 LLM（B-3）
    provider = cfg.agent.provider if use_llm else "offline"
    mdl = model or cfg.agent.react_model
    try:
        events.emit("phase", "ReAct 量化研究 Agent 启动", phase="规划", level="good",
                    thinking=f"任务：{task}",
                    detail=f"标的 {symbol} · 区间 {start}~{end} · 调度器 {provider}" + (f" · 模型 {mdl}" if use_llm else ""))

        raw, dates = _load_symbol_bars(cfg, symbol, start, end)
        if raw is None or raw.empty:
            events.emit("warn", "数据缺失", phase="规划", level="bad",
                        detail=f"未找到 {symbol} 在 {start}~{end} 的分钟数据。")
            report = {"verdict": f"无 {symbol} 的分钟数据，无法分析。", "verdict_level": "bad",
                      "strengths": [], "risks": [], "next_steps": ["确认该股代码与数据覆盖区间"]}
            run = _assemble(run_id, symbol, task, start, end, cfg, provider, False, [], {"report": report}, report, mdl)
            writer.write("react_run", run)
            _write_index(writer, run_id, symbol, start, end, cfg, report)
            return run_id

        df = intraday.prepare(raw)
        df = intraday.forward_returns(df, HORIZONS)
        st = {"df": df, "resolution": cfg.resolution, "sections": {}, "factors": None, "best": None,
              "cfg": cfg, "symbol": symbol, "dates": dates,
              "use_llm": use_llm and llm.available(provider), "model": mdl}

        use = use_llm and llm.available(provider)
        llm_attempted = use
        history: list[dict] = []
        steps: list[dict] = []
        executed: set[str] = set()
        offline_i = 0

        for _ in range(max_steps):
            events.check_cancel()   # 步边界协作式取消（与 pipeline 一致：当前步结束后停止）
            decision = _llm_decide(task, symbol, history, provider, mdl) if use else None
            if decision is None:
                if use:
                    log.warning("ReAct 调度器 LLM 不可用/无效，回退离线顺序策略")
                    events.emit("warn", "调度降级为离线确定性顺序", phase="规划", level="warn",
                                detail="LLM 调度器不可用或输出无效，后续按固定顺序执行（非自主决策）")
                use = False
                while offline_i < len(OFFLINE_SEQUENCE) and OFFLINE_SEQUENCE[offline_i] in executed:
                    offline_i += 1
                if offline_i >= len(OFFLINE_SEQUENCE):
                    break
                action = OFFLINE_SEQUENCE[offline_i]
                thought = _offline_thought(action, st)
            else:
                action = decision["action"]
                thought = decision["thought"] or _offline_thought(action, st)
                if action == "draft_strategy" and decision.get("input"):
                    st["strategy_overrides"] = decision["input"]
                # 防止 LLM 在未完成前过早重复或空转
                if action in executed and action != "finalize":
                    action = next((a for a in OFFLINE_SEQUENCE if a not in executed), "finalize")

            label, _, sec_name = TOOLS[action]
            events.emit("think", f"{label} · 思考", phase=label, thinking=thought)
            events.emit("tool", TOOLS[action][1], phase=label, method=action)
            obs, sec = _run_tool(action, st)
            summary = _obs_summary(action, obs)
            events.emit("result", f"{label} · 结果", phase=label, detail=summary,
                        level=("good" if action == "finalize" and st["sections"]["report"]["verdict_level"] == "good" else "info"),
                        artifact={"type": "react_section", "ref": sec, "section": sec})
            steps.append({"i": len(steps) + 1, "action": action, "agent": label, "thought": thought,
                          "observation": summary, "section": sec})
            history.append({"action": action, "thought": thought, "observation": summary})
            executed.add(action)
            # 逐步落盘，使前端运行中即可增量渲染产物卡
            writer.write("react_run", _assemble(run_id, symbol, task, start, end, cfg, provider, use, steps,
                                                st["sections"], st["sections"].get("report") or _PARTIAL_REPORT, mdl))
            if action == "finalize":
                break

        if "report" not in st["sections"]:
            st["sections"]["report"] = _chief(st)
        report = st["sections"]["report"]
        events.emit("phase", "研究结束", phase="完成", level=report.get("verdict_level", "info"),
                    thinking=report.get("verdict", ""))

        run = _assemble(run_id, symbol, task, start, end, cfg, provider, llm_attempted and use, steps, st["sections"], report, mdl)
        writer.write("react_run", run)
        _write_index(writer, run_id, symbol, start, end, cfg, report)
        log.info("=== ReAct 完成：runs/%s ===", run_id)
        return run_id
    finally:
        events.set_sink(None)
        events.set_current_run(None)


# 干预时需失效重算的下游 section（被改动步骤之后的都要重算）
_DOWNSTREAM = {
    "test_factors": ["factor_tests", "strategy", "backtest", "risk", "cross_section", "report"],
    "draft_strategy": ["strategy", "backtest", "risk", "cross_section", "report"],
    "backtest": ["backtest", "risk", "cross_section", "report"],
    "assess_risk": ["risk", "report"],
    "validate_universe": ["cross_section", "report"],
}


def continue_react(cfg: AppConfig, run_id: str, instruction: str, use_llm: bool = True,
                   model: str | None = None, max_steps: int = 6) -> str:
    """中途追问/干预：载入已有 ReAct 运行，注入用户指令后继续循环（可改参数、重算下游、补做步骤）。"""
    import os

    run = read_artifact(run_id, "react_run")
    if not run or run.get("kind") != "react":
        raise ValueError(f"未找到可续的 ReAct 运行：{run_id}")
    writer = RunWriter(run_id)
    sink = events.EventSink(RUNS_DIR / run_id / "events.jsonl", truncate=False)
    events.set_sink(sink)
    events.set_current_run(run_id)
    llm.set_llm_mode(os.environ.get("ALPHAFORGE_LLM_MODE", cfg.agent.llm_mode))
    provider = cfg.agent.provider if use_llm else "offline"
    mdl = model or run.get("model") or cfg.agent.react_model
    try:
        events.emit("think", "用户追加指令", phase="追问", level="info",
                    thinking=instruction, detail="据此调整后续步骤并继续循环")
        symbol = run["symbol"]
        start, end = run["range"]
        raw, dates = _load_symbol_bars(cfg, symbol, start, end)
        if raw is None or raw.empty:
            return run_id
        df = intraday.forward_returns(intraday.prepare(raw), HORIZONS)
        sections = dict(run.get("sections", {}))
        factors = [f["name"] for f in (sections.get("factors", {}) or {}).get("factors", [])] or None
        best = (sections.get("factor_tests", {}) or {}).get("best")
        st = {"df": df, "resolution": run["resolution"], "sections": sections, "factors": factors,
              "best": best, "cfg": cfg, "symbol": symbol, "dates": dates,
              "use_llm": use_llm and llm.available(provider), "model": mdl}
        history = [{"action": s["action"], "thought": s["thought"], "observation": s["observation"]}
                   for s in run.get("steps", [])]
        history.append({"action": "user_note", "thought": f"用户追加指令：{instruction}", "observation": "(待响应)"})
        steps = list(run.get("steps", []))
        steps.append({"i": len(steps) + 1, "action": "user_note", "agent": "用户", "thought": instruction,
                      "observation": "已接收，调整后续步骤", "section": "none"})
        use = use_llm and llm.available(provider)

        for _ in range(max_steps):
            events.check_cancel()   # 步边界协作式取消
            decision = _llm_decide(run["task"], symbol, history, provider, mdl, instruction=instruction) if use else None
            if decision is None:
                use = False
                action = "validate_universe" if "cross_section" not in sections else "finalize"
                thought, inp = _offline_thought(action, st), {}
            else:
                action = decision["action"]
                thought = decision["thought"] or _offline_thought(action, st)
                inp = decision.get("input") or {}
            if action == "draft_strategy" and inp:
                st["strategy_overrides"] = inp
            for s in _DOWNSTREAM.get(action, []):
                sections.pop(s, None)
            label = TOOLS[action][0]
            events.emit("think", f"{label} · 思考", phase=label, thinking=thought)
            events.emit("tool", TOOLS[action][1], phase=label, method=action)
            obs, sec = _run_tool(action, st)
            summary = _obs_summary(action, obs)
            events.emit("result", f"{label} · 结果", phase=label, detail=summary,
                        artifact={"type": "react_section", "ref": sec, "section": sec})
            steps.append({"i": len(steps) + 1, "action": action, "agent": label, "thought": thought,
                          "observation": summary, "section": sec})
            history.append({"action": action, "thought": thought, "observation": summary})
            writer.write("react_run", _assemble(run_id, symbol, run["task"], start, end, cfg, provider, use, steps,
                                                sections, sections.get("report") or _PARTIAL_REPORT, mdl))
            if action == "finalize":
                break

        if "report" not in sections:
            sections["report"] = _chief(st)
        report = sections["report"]
        events.emit("phase", "追问处理完成", phase="完成", level=report.get("verdict_level", "info"),
                    thinking=report.get("verdict", ""))
        run_out = _assemble(run_id, symbol, run["task"], start, end, cfg, provider, use, steps, sections, report, mdl)
        run_out["interventions"] = list(run.get("interventions", [])) + [instruction]
        writer.write("react_run", run_out)
        log.info("=== ReAct 续跑完成：runs/%s ===", run_id)
        return run_id
    finally:
        events.set_sink(None)
        events.set_current_run(None)


def _assemble(run_id, symbol, task, start, end, cfg, provider, used_llm, steps, sections, report, model="") -> dict:
    best = (sections.get("factor_tests") or {}).get("best")
    return {
        "kind": "react", "run_id": run_id, "created": _dt.datetime.now().isoformat(timespec="seconds"),
        "symbol": symbol, "task": task, "range": [start, end], "resolution": cfg.resolution,
        "provider": provider, "used_llm": bool(used_llm), "model": model if used_llm else "",
        "steps": steps, "sections": sections, "report": report, "best_factor": best,
        "caveat": "单票日内研究；因子只用 trailing 信息，无未来函数；阈值为全样本内标定（草案级），"
                  "未计滑点；结论需经股票池与样本外验证。",
    }


def _write_index(writer: RunWriter, run_id, symbol, start, end, cfg, report) -> None:
    writer.write_index({
        "created": _dt.datetime.now().isoformat(timespec="seconds"),
        "summary": {"kind": "react", "symbol": symbol, "range": [start, end], "resolution": cfg.resolution,
                    "verdict_level": report.get("verdict_level"), "with_experiments": False},
        "artifacts": ["react_run"],
    })
