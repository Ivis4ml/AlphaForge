"""全链路 eval pipeline（apps 层编排）：数据新鲜度 → 数据底座 → 舆情 → 因子 → 单因子评估
→ 治理门控 → 显著性 → 组合 → 市场状态 → Alpha/Beta 归因 → 评分卡 → 发现（密封）→ GRPO 组合
→ 候选对比 → 因子产出 → 尽调报告 → advisor 评审 → 索引。

结构移植自 A 股 ``mfa/pipeline.py`` 的 stage 编排（recipe）与 ``_safe`` 容错模式，按 AlphaForge
新分层与美股 T+0 适配：

- 市场无关：买卖结算锚点经 ``MarketSpec.calendar.settlement_anchor`` 注入（美股 T+0 = 当日卖出映射
  ``plan.sell_date_map`` + 卖点分钟 ``plan.sell_minute``；``sell_postpone = spec.supports_sell_postpone``，美股为 False）。
- 可复现：固定随机种子；run_id 在未显式给出时由 (start, end) + 进程内计数派生（不调用 datetime 破坏确定性）；
  离线确定性 provider（use_llm=False 时强制 offline），无任何外部网络。
- 每步独立容错：单步失败经 ``_safe`` 记入 ``stage_errors`` 并写一个 ``{"error": ...}`` 产物，绝不中断整体运行。
- sealed-once 接线：发现循环与 GRPO 组合搜索都收到 ``SealedOnceLedger`` + ``KernelGate``，封闭段评估为一次性消费、
  结构性强制（二次评估抛 SealedViolation）。

apps 层可 import 全部下层（铁律允许）。
"""

from __future__ import annotations

import os
import threading
import traceback
from dataclasses import replace

import numpy as np
import pandas as pd

from alphaforge.config import AppConfig, load_config
from alphaforge.core.utils import clean_floats, get_logger, set_seed, write_json
from alphaforge.kernel import io as events
from alphaforge.kernel.io import EventSink, emit, set_current_run, set_sink
from alphaforge.kernel.runtime.artifacts import RUNS_DIR, RunWriter

log = get_logger("alphaforge.apps.pipeline")

# run_id 派生计数（进程内单调；保证同进程内多次无 run_id 调用不撞目录，且不依赖 wall-clock）。
_RUN_SEQ_LOCK = threading.Lock()
_RUN_SEQ = 0


def _next_run_seq() -> int:
    global _RUN_SEQ
    with _RUN_SEQ_LOCK:
        _RUN_SEQ += 1
        return _RUN_SEQ


def _derive_run_id(start: str, end: str) -> str:
    """由区间端点 + 进程内计数派生确定性 run_id（不调用 datetime，保可复现）。"""
    s = str(start).replace("-", "")
    e = str(end).replace("-", "")
    return f"run_{s}_{e}_{_next_run_seq():03d}"


def _safe(step: str, fn, default=None):
    """执行单步并捕获异常：取消穿透冒泡，其余异常记为 {error, trace} 不中断流水线（移植自 mfa._safe）。"""
    try:
        return fn()
    except events.RunCancelled:
        raise   # 取消必须穿透 _safe，否则会被记成普通步骤错误、流水线继续，导致取消失效
    except Exception as e:  # noqa: BLE001
        log.warning("步骤 %s 失败：%s", step, e)
        return {"error": str(e), "trace": traceback.format_exc()[-1500:]}


def _is_err(obj) -> bool:
    return isinstance(obj, dict) and bool(obj.get("error"))


def run_pipeline(
    cfg: AppConfig,
    start: str,
    end: str,
    symbols: list[str] | None = None,
    run_id: str | None = None,
    max_factors: int | None = None,
    with_experiments: bool = True,
    use_llm: bool = False,
    with_sentiment: bool = True,
) -> str:
    """运行全链路 eval pipeline，产物写入 ``runs/<run_id>/``，返回 run_id。

    Args:
        cfg: AppConfig（market / data / backtest / agent / cost 等口径）。
        start, end: 区间端点（'YYYY-MM-DD'）。
        symbols: 显式标的列表；None 时由 spec.universe 选池。
        run_id: 运行标识；None 时由 (start, end) + 进程内计数派生（确定性）。
        max_factors: 单因子评估纳入的因子数上限（默认 8，控制离线快速跑通）。
        with_experiments: True（默认，GUI 期望实验产物）时跑四实验 + 消融，写 experiments/exp1..exp4 + ablation。
        use_llm: True 时启用配置 provider；False（默认）强制 offline 确定性 provider，离线可复现。
        with_sentiment: True 时跑舆情阶段（新闻 digest + Fear&Greed + 注册情绪因子）。

    Returns:
        run_id 字符串。
    """
    from alphaforge.core.factors import default_registry
    from alphaforge.core.factors.library import compute_factor_matrix
    from alphaforge.core.factors.normalize import neutralize, standardize_cross_section
    from alphaforge.kernel import llm
    from alphaforge.kernel.guardrails.capability import KernelGate
    from alphaforge.kernel.guardrails.protocol import TrialCounter, plan_budget
    from alphaforge.kernel.guardrails.sealed_once import SealedOnceLedger
    from alphaforge.market import get_market

    set_seed(cfg.seed)
    llm.set_llm_mode(os.environ.get("ALPHAFORGE_LLM_MODE", cfg.agent.llm_mode))   # 双轨 LLM
    if not use_llm:
        # 默认全链路用离线确定性 provider，保证快速可复现；use_llm 时启用配置的 claude_cli 等
        cfg = replace(cfg, agent=replace(cfg.agent, provider="offline"))

    max_factors = max_factors if max_factors is not None else 8
    counter = TrialCounter()   # 全局试验计数（M-5）：贯穿 单因子组合/发现/GRPO，供 DSR 用真实 n_trials
    run_id = run_id or _derive_run_id(start, end)
    writer = RunWriter(run_id)
    sink = EventSink(RUNS_DIR / run_id / "events.jsonl")
    set_sink(sink)
    set_current_run(run_id)

    spec = get_market(cfg.market.market_id)
    benchmark = spec.benchmark_symbols()[0] if spec.benchmark_symbols() else cfg.market.benchmark
    buy_times = cfg.backtest.buy_times(cfg.resolution)
    rep_buy, rep_sell = cfg.representative_combo
    sell_postpone = bool(spec.supports_sell_postpone)   # 美股 T+0 = False（按 spec，而非配置默认）

    stage_errors: list[dict] = []

    def _record(stage: str, obj):
        if _is_err(obj):
            stage_errors.append({"stage": stage, "error": obj.get("error")})
        return obj

    log.info("=== pipeline %s | %s..%s | market=%s res=%s ===",
             run_id, start, end, cfg.market.market_id, cfg.resolution)

    # 这些跨阶段对象在多个阶段被读取/聚合，提前以容错默认初始化（任一前置阶段失败不致后续 NameError）。
    panel: pd.DataFrame | None = None
    meta: dict = {}
    registry = default_registry()
    fm: pd.DataFrame | None = None
    plan = None
    news_items: list = []
    single: dict = {}
    gov: dict = {}
    sig: dict = {}
    port: dict = {}
    agent_out: dict = {}
    tape: dict = {}
    state: dict = {}
    attribution: dict = {}
    sc: dict = {}
    disc: dict = {}
    combo: dict = {}
    cmp_out: dict = {}
    dossier: dict = {}
    advisor: dict = {}
    factor_ids: list[str] = []
    ranking: list[dict] = []
    gated: list[str] = []
    top_fid: str | None = None
    manifest_obj: dict = {}

    try:
        emit("phase", "启动全链路 eval pipeline", phase="启动", level="good",
             thinking=(f"目标：在合成 {cfg.resolution} 美股分钟面板上跑通 数据→舆情→因子→单因子评估→治理→"
                       f"显著性→组合→状态→归因→评分卡→发现(密封)→GRPO 组合→候选对比→因子产出→尽调→advisor 的完整流程。"
                       f"区间 {start}~{end}，口径 {cfg.caliber_version}。"),
             detail=f"market={cfg.market.market_id}；provider={cfg.agent.provider}；代表性买卖 {rep_buy}->{rep_sell}（T+0）。")

        # 1) 全局试验预算登记（a-priori，供 DSR 用真实搜索空间紧缩）
        ledger = SealedOnceLedger(RUNS_DIR / run_id / "sealed_ledger.json", run_id=run_id)
        gate = KernelGate(run_id=run_id)
        plan_budget(counter, cfg, max_factors)

        # 2) 数据新鲜度（纯函数健康信号，先于建面板给占位；建面板后用真实 meta 重算覆盖）
        events.check_cancel()
        freshness = _record("data_freshness", _safe("data_freshness", lambda: _data_freshness(meta)))
        writer.write("data_freshness", freshness)

        # 3) 数据底座 + 质量报告 + manifest
        events.check_cancel()
        emit("tool", "载入合成美股分钟面板", phase="数据底座", method="build_panel",
             thinking="按 MarketSpec 装配 PIT 面板（日历/可交易性/公司行动/选池注入），只用 trailing 信息，杜绝未来函数。")
        panel, meta = _build_panel(cfg, start, end, symbols)
        dq = _record("data_quality", _safe("data_quality", lambda: _quality(panel, meta)))
        writer.write("data_quality", dq)
        # 面板就绪后用真实 meta 重算数据新鲜度并覆盖占位产物（与 mfa 在 build 后诊断同义）。
        freshness = _record("data_freshness", _safe("data_freshness", lambda: _data_freshness(meta)))
        writer.write("data_freshness", freshness)
        plan = spec.calendar.settlement_anchor(sorted(panel["trade_date"].unique().tolist()), rep_buy, rep_sell) \
            if len(panel) else None
        manifest_obj = _build_manifest(run_id, cfg, spec, start, end, meta, plan, buy_times)
        writer.write("manifest", manifest_obj)
        emit("result", "面板就绪", phase="数据底座",
             level="good" if (isinstance(dq, dict) and dq.get("ok")) else "warn",
             metrics={"股票数": meta.get("n_symbols"), "交易日": meta.get("minute_days_available"),
                      "样本行数": int(len(panel)) if panel is not None else 0},
             artifact={"type": "data_quality", "ref": "data_quality"})

        # 4) 舆情上下文（前置辅助信号）：新闻 digest + Fear&Greed；注册情绪因子进 registry
        if with_sentiment:
            events.check_cancel()
            emit("tool", "舆情上下文（辅助信号）", phase="舆情上下文", method="news_digest / fear_greed",
                 thinking="先读舆情作为分钟线因子的辅助先验：多源新闻聚合 + CNN 风格 Fear&Greed；情绪含模型维前视警示，按 PIT available_time 对齐。")
            sent = _record("sentiment", _safe("sentiment",
                                              lambda: _sentiment(cfg, panel, registry, start, end, benchmark)))
            if isinstance(sent, dict) and not sent.get("error"):
                news_items = sent.get("news_items", [])
                writer.write("news_digest", sent.get("news_digest", {}))
                writer.write("fear_greed", sent.get("fear_greed", {}))
                if sent.get("panel_with_sentiment") is not None:
                    panel = sent["panel_with_sentiment"]   # 情绪列已广播进面板，供后续因子矩阵复用
                emit("result", "舆情上下文就绪", phase="舆情上下文", level="good",
                     metrics={"新闻数": (sent.get("news_digest") or {}).get("n_news"),
                              "Fear&Greed": (sent.get("fear_greed") or {}).get("value"),
                              "情绪因子数": sent.get("n_sentiment_factors")},
                     artifact={"type": "news_digest", "ref": "news_digest"})
            else:
                writer.write("news_digest", sent if _is_err(sent) else {"available": False})
                writer.write("fear_greed", {"available": False})

        # 5) 因子矩阵 + 横截面标准化（+ 可选中性化）
        events.check_cancel()
        emit("tool", "构建因子矩阵并横截面标准化", phase="因子矩阵", method="compute_factor_matrix",
             thinking="按因子库计算分钟线因子，再做去极值 + 稳健标准化 + 可选中性化，使不同因子可比、可组合。")
        factors_out = _record("factors", _safe(
            "factors", lambda: _factors(cfg, panel, registry, max_factors, standardize_cross_section, neutralize,
                                        compute_factor_matrix)))
        if isinstance(factors_out, dict) and not factors_out.get("error"):
            fm = factors_out.pop("_fm", None)
            factor_ids = factors_out.get("factor_ids", [])
            writer.write("factors", {k: v for k, v in factors_out.items() if k != "factor_ids"})
            emit("result", "因子矩阵就绪", phase="因子矩阵",
                 metrics={"因子数": len(factor_ids), "中性化": bool(cfg.neutralize)},
                 artifact={"type": "factors", "ref": "factors"})
        else:
            writer.write("factors", factors_out)

        if fm is None:
            # 因子矩阵失败：后续阶段无可用矩阵，写最小索引后安全返回（不抛）。
            # 实验未跑，索引以 with_experiments=False 声明，避免出现指向缺失实验产物的空视图。
            return _finalize_index(writer, run_id, cfg, start, end, meta, factor_ids, ranking,
                                   top_fid, counter, advisor, stage_errors, False,
                                   with_sentiment, note="因子矩阵不可用，后续阶段跳过。")

        # 6) 单因子评估：36 组合（美股 T+0 结算锚点）
        events.check_cancel()
        emit("tool", "36 组合回测（买点×卖点×分位）", phase="单因子评估", method="run_36_combo",
             thinking="对每个因子在买卖时点组合上算 RankIC 与 top 分位组合净收益；美股 T+0 用当日卖出映射 + 卖点分钟。")
        single = _record("single_factor", _safe(
            "single_factor", lambda: _single_factor_eval(fm, registry, cfg, factor_ids, buy_times,
                                                         rep_buy, rep_sell, plan, sell_postpone, counter)))
        writer.write("single_factor", single)
        ranking = single.get("ranking", []) if isinstance(single, dict) else []
        if ranking:
            emit("result", "单因子评估完成", phase="单因子评估", level="good",
                 metrics={"最强(|IC|)候选": ranking[0].get("factor_id"), "RankIC": ranking[0].get("rank_ic")},
                 artifact={"type": "single_factor", "ref": "single_factor"})

        # 7) 治理门控（硬门控前置）：walk_forward_ic + NW p → BH-FDR + DSR + no-lookahead + hard_gate
        events.check_cancel()
        emit("tool", "治理门控", phase="治理门控", method="no-lookahead / FDR(NW) / DSR / hard_gate",
             thinking="把治理前置为硬门控：无未来函数、FDR 用 Newey-West p、净收益 DSR 配全局试验数、不可放松的 hard_gate。")
        gov = _record("governance", _safe(
            "governance", lambda: _governance(fm, registry, single, factor_ids, cfg, rep_buy, rep_sell, counter)))
        writer.write("governance", gov)
        gated = gov.get("gated_top_factors", []) if isinstance(gov, dict) else []
        top_gated = bool(gated)
        top_fid = (gated[0] if gated else
                   (ranking[0]["factor_id"] if ranking else (factor_ids[0] if factor_ids else None)))
        if isinstance(gov, dict) and not gov.get("error"):
            emit("gate", ("代表因子已过治理门控" if top_gated else "无因子过治理门控（回退最强 |IC|，仅供探索）"),
                 phase="治理门控", level="good" if top_gated else "warn",
                 detail=f"全局试验数 n_trials={counter.total}；过门控因子 {len(gated)} 个",
                 metrics={"无未来函数": (gov.get("no_lookahead") or {}).get("all_pass"),
                          "FDR 拒绝数": (gov.get("fdr") or {}).get("n_significant"),
                          "过门控因子数": gov.get("n_gated"), "top 因子": top_fid, "top 过门控": top_gated,
                          "hard_gate 通过": (gov.get("hard_gate") or {}).get("pass")},
                 artifact={"type": "governance", "ref": "governance"})

        # 8) 回归显著性（Newey-West + Fama-MacBeth）—— 对入选 top_fid
        if top_fid:
            emit("tool", "回归显著性检验", phase="回归显著性", method="Newey-West HAC + Fama-MacBeth",
                 thinking="日度 IC 有自相关，简单 t 高估显著性；用 NW-HAC 校正 RankIC t 值，再做 Fama-MacBeth 截面回归。")
            sig = _record("significance", _safe(
                "significance", lambda: _significance(fm, top_fid, rep_buy, rep_sell, plan, sell_postpone)))
            writer.write("significance", sig)
            if isinstance(sig, dict) and sig.get("rank_ic_nw"):
                emit("gate", sig.get("verdict", "显著性结论"), phase="回归显著性", level=sig.get("level", "info"),
                     metrics={"RankIC NW t": (sig.get("rank_ic_nw") or {}).get("t_nw"),
                              "FM 斜率": (sig.get("fama_macbeth") or {}).get("mean_beta"),
                              "FM NW t": (sig.get("fama_macbeth") or {}).get("t_nw")},
                     artifact={"type": "significance", "ref": "significance"})

        # 9) 组合构建：等权/rank/score + 换手惩罚
        if top_fid:
            emit("tool", "组合构建与换手惩罚", phase="组合构建", method="portfolio_compare",
                 thinking="在 top 分位内按 等权/rank/score 赋权，用相邻日权重变化算实际换手扣成本。")
            port = _record("portfolio", _safe(
                "portfolio", lambda: _portfolio(fm, registry, cfg, top_fid, rep_buy, rep_sell, plan, sell_postpone)))
            writer.write("portfolio", port)
            if isinstance(port, dict) and port.get("comparison"):
                rk = next((r for r in port["comparison"] if r["scheme"] == "rank"), {})
                emit("result", "组合构建完成", phase="组合构建", level="good",
                     metrics={"rank 净日收益(realized)": rk.get("net_realized_mean"),
                              "rank 平均换手": rk.get("mean_turnover"),
                              "rank 有效持仓": rk.get("mean_eff_holdings")},
                     artifact={"type": "portfolio", "ref": "portfolio"})

        # 10) 市场状态识别（regime）
        emit("tool", "市场状态识别", phase="市场状态", method="daily_market_state",
             thinking="按波动 / 趋势 / 宽度给每天打 regime 标签，检查因子在不同状态下的 IC 稳定性。")
        state = _record("market_state", _safe("market_state", lambda: _market_state(fm, single, cfg)))
        writer.write("market_state", state)
        emit("result", "状态分层完成", phase="市场状态", artifact={"type": "market_state", "ref": "market_state"})

        # 11) Alpha/Beta 归因 + 容量
        if top_fid:
            emit("tool", "Alpha/Beta 归因与容量诊断", phase="Alpha/Beta 归因", method="alpha_beta_decompose / capacity_curve",
                 thinking="把组合净收益对基准回归，分解市场 beta 暴露与残差 alpha；再用 ADV + 平方根冲击算净 Sharpe 随 AUM 衰减。")
            attribution = _record("alpha_beta", _safe(
                "alpha_beta", lambda: _alpha_beta(fm, registry, cfg, top_fid, state, benchmark,
                                                 rep_buy, rep_sell, plan, sell_postpone)))
            writer.write("alpha_beta", attribution)
            if isinstance(attribution, dict) and not attribution.get("error"):
                ab = attribution.get("portfolio_attribution") or {}
                emit("gate", attribution.get("headline", "Alpha/Beta 归因完成"), phase="Alpha/Beta 归因",
                     level=attribution.get("level", "info"), detail=attribution.get("verdict", ""),
                     metrics={"组合净 beta": ab.get("net_beta"),
                              "beta 解释方差占比": ab.get("beta_explained_var_ratio"),
                              "残差 alpha 显著": ab.get("residual_alpha_significant")},
                     artifact={"type": "alpha_beta", "ref": "alpha_beta"})

        # 12) 可投资性评分卡
        if top_fid:
            from alphaforge.core.report.scorecard import build_scorecard
            _rt_bps = round(cfg.cost.to_model().roundtrip * 1e4, 2)
            sc = _record("scorecard", _safe(
                "scorecard", lambda: build_scorecard(single, gov, attribution, top_fid, _rt_bps)))
            writer.write("scorecard", sc)
            if isinstance(sc, dict) and not sc.get("error"):
                _lvl = {"green": "good", "yellow": "warn", "red": "bad", "gray": "info"}.get(sc.get("overall_color"), "info")
                emit("gate", f"可投资性评分卡（整体 {sc.get('overall_color')}；过门控 {sc.get('gated_fdr_nw')}）",
                     phase="可投资性评分卡", level=_lvl,
                     metrics={"整体": sc.get("overall_color"), "过门控(FDR-NW)": sc.get("gated_fdr_nw")},
                     artifact={"type": "scorecard", "ref": "scorecard"})

        # 12.5) 因子搜寻 Agent（逐轮事件在 loop.py 内发出；非封闭段，不接 ledger/gate）
        events.check_cancel()
        emit("phase", "因子搜寻 Agent", phase="搜寻 Agent",
             thinking="在基因子上提议变体 → 预筛 → 评估 IC → 留优迭代 → 方向归一组合，自身可在发现上复合（美股 T+0 IC 口径）。")
        agent_out = _record("agent_search", _safe(
            "agent_search", lambda: _agent_search(fm, registry, cfg, factor_ids, rep_buy, rep_sell, plan)))
        writer.write("agent_search", agent_out)
        if isinstance(agent_out, dict) and not agent_out.get("error"):
            emit("result", "搜寻完成", phase="搜寻 Agent", level="good",
                 metrics={"发现候选数": agent_out.get("n_discovered")},
                 artifact={"type": "agent_search", "ref": "agent_search"})

        # 13) 因子发现（密封评估，sealed-once 接线：ledger + gate）
        events.check_cancel()
        emit("phase", "LLM 因子发现（密封评估）", phase="因子发现",
             thinking="编辑器提带可证伪假设的新因子 → 机械门控 → 封闭测试只开一次（sealed-once 账本 + 能力令牌强制），再贪心前向组合。")
        disc = _record("discovery", _safe(
            "discovery", lambda: _discovery(fm, registry, cfg, run_id, rep_buy, rep_sell, counter, ledger, gate)))
        writer.write("discovery", disc)
        if isinstance(disc, dict) and not disc.get("error"):
            _ds = disc.get("summary", {})
            emit("result", "发现完成", phase="因子发现", level="good",
                 metrics={"试验数": _ds.get("n_trials"), "接受数": _ds.get("n_accepted"),
                          "封闭验证数": _ds.get("primary_metric_sealed_validated")},
                 artifact={"type": "discovery", "ref": "discovery"})

        # 14) GRPO 群体组合搜索（sealed-once 接线）
        events.check_cancel()
        emit("phase", "组合构建 · GRPO 群体搜索", phase="组合构建·GRPO",
             thinking="派多视角 proposer 并行找多因子组合 → 多目标 Pareto → 反思 loop；封闭段对前沿各评一次（sealed-once 强制）。")
        combo = _record("factor_combo", _safe(
            "factor_combo", lambda: _group_combo(fm, registry, cfg, rep_buy, rep_sell, counter, use_llm, ledger, gate)))
        writer.write("factor_combo", combo)
        if isinstance(combo, dict) and combo.get("pareto_front"):
            pf = combo["pareto_front"]
            emit("result", "组合构建完成（GRPO）", phase="组合构建·GRPO", level="good",
                 metrics={"前沿大小": len(pf), "归档": combo.get("archive_size"),
                          "最优组合": "+".join(pf[0].get("factors", [])) if pf else None,
                          "候选总数": combo.get("n_candidates_total")},
                 artifact={"type": "factor_combo", "ref": "factor_combo"})

        # 15) 候选对比与决策层（注入重算 callables）
        events.check_cancel()
        emit("tool", "候选对比与决策层", phase="候选对比", method="candidate_comparison",
             thinking="把尽调透镜应用到 gated 单因子 + GRPO 组合，按透明字典序分层排序，回应『高 IC≠可投资』。")
        _ct_before = counter.total   # 候选对比是事后诊断，不应改变试验计数
        cmp_out = _record("candidate_comparison", _safe(
            "candidate_comparison", lambda: _candidate_comparison(fm, registry, cfg, gated, combo, benchmark,
                                                                 rep_buy, rep_sell, plan, sell_postpone)))
        if counter.total != _ct_before:
            log.warning("候选对比改变了试验计数 %d->%d（应为诊断不计入）", _ct_before, counter.total)
        writer.write("candidate_comparison", cmp_out)
        if isinstance(cmp_out, dict) and not cmp_out.get("error") and cmp_out.get("available") is not False:
            emit("result", "候选对比就绪（多维诊断对照·非投资建议）", phase="候选对比", level="good",
                 metrics={"单因子候选": len(cmp_out.get("single_layer") or []),
                          "组合候选": len(cmp_out.get("combo_layer") or [])},
                 artifact={"type": "candidate_comparison", "ref": "candidate_comparison"})

        # 16) 因子产出（对外交付）
        emit("tool", "整理因子产出与对外对接", phase="因子产出", method="factor_export",
             thinking="把找到的单因子 + GRPO 组合整理成卡片 + 完整可运行 Python + 对接 manifest。")
        from alphaforge.core.report.factor_export import build_factor_export
        fx = _record("factor_export", _safe(
            "factor_export", lambda: build_factor_export(registry, ranking, gated, combo, cfg)))
        writer.write("factor_export", fx)
        if isinstance(fx, dict) and not fx.get("error"):
            cc = fx.get("counts") or {}
            emit("result", "因子产出就绪（可记录/可执行/可对接）", phase="因子产出", level="good",
                 metrics={"单因子": cc.get("single"), "GRPO 组合": cc.get("grpo"), "MCTS 组合": cc.get("mcts")},
                 artifact={"type": "factor_export", "ref": "factor_export"})

        # 16.5) 交易动画（多策略选择卡）：单因子(过门控/最强) + GRPO/MCTS 组合各还原 买入→持有→次日卖出。
        emit("tool", "还原买入 → 持有 → 当日卖出（多策略）", phase="交易明细", method="capture_trade_tape",
             thinking="把每个找到的策略（单因子与组合）变成可执行交易序列，做成选择卡供挑选回看；美股 T+0 当日结算。")
        tape = _record("trade_tape", _safe(
            "trade_tape", lambda: _trade_tapes(fm, registry, cfg, gated, ranking, combo, rep_buy, rep_sell, plan, sell_postpone)))
        writer.write("trade_tape", tape)
        if isinstance(tape, dict) and tape.get("tapes"):
            emit("result", "交易序列就绪（多策略）", phase="交易明细", level="good",
                 metrics={"可选策略数": len(tape["tapes"]), "默认": (tape.get("primary_label") or "")},
                 artifact={"type": "trade_tape", "ref": "trade_tape"})

        # 16.7) 受控实验与消融（四实验 + ablation）：GUI 实验视图读 experiments/exp1..exp4 + ablation。
        if with_experiments:
            events.check_cancel()
            from alphaforge.apps.experiments import (
                ablation,
                exp1_llm_improve,
                exp2_dynamic_exit,
                exp3_multifactor,
                exp4_sentiment,
            )
            emit("tool", "对照实验与消融", phase="实验", method="exp1-4 + ablation",
                 thinking="实验一 LLM 改进因子、实验二动态卖出、实验三多因子组合、实验四舆情；消融看各成分边际贡献。")
            # A/B 实验保留两种搜索各自找到的组合：each 标注来源（__src），both 各取 top2、单模式 top3。
            _exp2_combos = [dict(c, __src=src) for src, c in _pick_combos(combo)]
            writer.write_experiment("exp1", _record("exp1", _safe(
                "exp1", lambda: exp1_llm_improve.run_exp1(fm, registry, cfg, rep_buy, rep_sell))))
            events.check_cancel()
            writer.write_experiment("exp2", _record("exp2", _safe(
                "exp2", lambda: exp2_dynamic_exit.run_exp2(
                    fm, registry, cfg, factor_ids[:6], rep_buy, rep_sell,
                    combos=_exp2_combos, combo_src=_combo_source(combo)))))
            events.check_cancel()
            writer.write_experiment("exp3", _record("exp3", _safe(
                "exp3", lambda: exp3_multifactor.run_exp3(fm, registry, cfg, rep_buy, rep_sell))))
            events.check_cancel()
            writer.write_experiment("exp4", _record("exp4", _safe(
                "exp4", lambda: exp4_sentiment.run_exp4(start, end, cfg=cfg))))
            events.check_cancel()
            writer.write_experiment("ablation", _record("ablation", _safe(
                "ablation", lambda: ablation.run_ablation(
                    fm, registry, cfg, top_fid or (factor_ids[0] if factor_ids else "rev_20b"), rep_buy, rep_sell))))
            emit("result", "实验完成", phase="实验", level="good",
                 artifact={"type": "experiments", "ref": "experiments/exp1"})

        # 17) 可审计尽调报告（纯只读聚合 + Markdown）
        from alphaforge.core.report.dossier_report import build_dossier
        _ct_before_dossier = counter.total
        dossier = _record("dossier_report", _safe(
            "dossier_report", lambda: build_dossier(run_id, manifest_obj, dq, gov, sig, attribution, sc,
                                                   cmp_out, combo, disc)))
        if counter.total != _ct_before_dossier:
            log.warning("尽调报告改变了试验计数 %d->%d（应为纯聚合）", _ct_before_dossier, counter.total)
        writer.write("dossier_report", dossier)
        if isinstance(dossier, dict) and dossier.get("markdown"):
            try:
                (writer.dir / "dossier_report.md").write_text(dossier["markdown"], encoding="utf-8")
            except Exception as e:  # noqa: BLE001
                log.warning("写 dossier_report.md 失败：%s", e)
        if isinstance(dossier, dict) and not dossier.get("error"):
            emit("result", "尽调报告就绪（聚合·可复现·非投资建议）", phase="尽调报告", level="good",
                 artifact={"type": "dossier_report", "ref": "dossier_report"})

        # 18) advisor 交叉评审（确定性、只读聚合 + 事件流过程自审）
        from alphaforge.kernel.subagents.advisor import build_advisor_review
        _ct_before_advisor = counter.total
        advisor = _record("advisor_review", _safe("advisor_review", lambda: build_advisor_review(
            manifest=manifest_obj, data_quality=dq, single_factor=single, governance=gov,
            significance=sig, portfolio=port, alpha_beta=attribution, scorecard=sc,
            candidate_comparison=cmp_out, discovery=disc, factor_combo=combo, trade_tape=tape,
            dossier_report=dossier, event_audit=events.read_events(sink.path))))
        if counter.total != _ct_before_advisor:
            log.warning("advisor 评审改变了试验计数 %d->%d（应为纯聚合）", _ct_before_advisor, counter.total)
        writer.write("advisor_review", advisor)
        _adv_overall = (advisor.get("overall") or {}) if isinstance(advisor, dict) else {}
        if isinstance(advisor, dict) and not advisor.get("error"):
            emit("result", "Advisor 交叉评审就绪（确定性·只读复核·非投资建议）", phase="交叉评审",
                 level=("bad" if _adv_overall.get("verdict") == "fail"
                        else "warn" if _adv_overall.get("verdict") == "watch" else "good"),
                 metrics={"裁决": _adv_overall.get("verdict"), "评分": _adv_overall.get("score"),
                          "advisor数": len(advisor.get("advisors") or [])},
                 artifact={"type": "advisor_review", "ref": "advisor_review"})

        # 19) 索引
        rid = _finalize_index(writer, run_id, cfg, start, end, meta, factor_ids, ranking,
                              top_fid, counter, advisor, stage_errors, with_experiments, with_sentiment)
        emit("phase", "流水线完成", phase="完成", level="good", metrics={"最优因子": top_fid},
             thinking=f"全部阶段完成，产物写入 runs/{run_id}/。失败阶段（如有）记入 index.summary.stage_errors。")
        log.info("=== pipeline 完成：runs/%s（失败阶段 %d 个）===", run_id, len(stage_errors))
        return rid
    finally:
        set_sink(None)
        set_current_run(None)
        events.clear_cancel(run_id)


# ===========================================================================
# 阶段实现（各为容错前提下的最小忠实编排，复用下层契约）
# ===========================================================================


def _data_freshness(meta: dict) -> dict:
    """数据新鲜度健康信号（纯函数，消费 build_panel 的 meta）。"""
    from alphaforge.kernel.io.freshness import build_data_freshness

    return build_data_freshness(meta or {}, news_coverage=None)


def _build_panel(cfg, start, end, symbols):
    from alphaforge.providers.data.panel import build_panel

    return build_panel(cfg, start, end, symbols=symbols, use_cache=True)


def _quality(panel, meta) -> dict:
    from alphaforge.providers.data.quality import quality_report

    return quality_report(panel, meta)


def _build_manifest(run_id, cfg, spec, start, end, meta, plan, buy_times) -> dict:
    """manifest：口径版本 / 市场 / 区间 / 分辨率 / 标的数 / 交易日 / 结算模式 / DATA_GAP。"""
    return {
        "run_id": run_id,
        "caliber_version": cfg.caliber_version,
        "reference_doc": getattr(cfg, "reference_doc", ""),
        "seed": cfg.seed,
        "market_id": spec.market_id,
        "market_spec": spec.as_dict(),
        "resolution": cfg.resolution,
        "range": [start, end],
        "n_symbols": meta.get("n_symbols"),
        "n_days": meta.get("minute_days_available"),
        "data_meta": meta,
        "buy_times": buy_times,
        "top_quantiles": cfg.backtest.top_quantiles,
        "settlement": (plan.as_dict() if plan is not None else {"mode": "unavailable"}),
        "settlement_mode": (plan.mode if plan is not None else None),
        "neutralize": bool(cfg.neutralize),
        "DATA_GAP": {
            "missing_trading_days": meta.get("minute_days_missing"),
            "missing_dates_sample": meta.get("missing_dates_sample", []),
            "caliber_change_events": meta.get("caliber_change_events", []),
            "note": ("合成美股数据用于离线端到端复现；情绪为词典法 + 供应商回算（模型维前视）；"
                     "缺真实行业/市值 PIT，中性化用成交额/成交量代理。设计文档无实测值。"),
        },
        "open_decisions": {"universe": cfg.universe.mode, "benchmark": cfg.market.benchmark,
                           "sell_postpone": bool(spec.supports_sell_postpone)},
    }


def _sentiment(cfg, panel, registry, start, end, benchmark) -> dict:
    """多源新闻 → 情绪因子注册 + 广播 + Fear&Greed + news digest（确定性、离线）。"""
    from alphaforge.providers.sentiment.digest import build_news_digest
    from alphaforge.providers.sentiment.factors import (
        attach_sentiment,
        register_sentiment_factors,
    )
    from alphaforge.providers.sentiment.fear_greed import fear_greed_index
    from alphaforge.providers.sentiment.news import MultiSourceNews

    tickers = sorted(panel["symbol"].unique().tolist()) if panel is not None and len(panel) else []
    sources = list(getattr(cfg.sentiment, "sources", ["reuters", "bloomberg", "wsj"]))
    news = MultiSourceNews(sources=sources, seed=cfg.seed)
    items = news.fetch(tickers, start, end)

    panel_s = attach_sentiment(panel, items, cfg) if panel is not None else panel
    # 注册情绪因子进 registry（重复 id 由 registry.register 抛错；此处仅在尚未注册时注册）。
    n_sent = 0
    if "news_sentiment_score" not in registry:
        before = len(registry.ids())
        register_sentiment_factors(registry, model_version=str(getattr(cfg.sentiment, "model_version", "lexicon-en-fin-v1")))
        n_sent = len(registry.ids()) - before

    fg = fear_greed_index(panel_s if panel_s is not None else panel, benchmark_symbol=benchmark, news_items=items)
    digest = build_news_digest(items, start, end, fear_greed=fg, provider="offline")
    return {
        "news_items": items,
        "panel_with_sentiment": panel_s,
        "news_digest": digest,
        "fear_greed": fg,
        "n_sentiment_factors": n_sent,
    }


def _factors(cfg, panel, registry, max_factors, standardize_cross_section, neutralize, compute_factor_matrix) -> dict:
    """因子矩阵 + 标准化（+ 中性化）。返回含 ``_fm`` 工作矩阵与 factors 产物字段。"""
    def _progress(i, n, fid):
        if i == n or i % max(1, n // 4) == 0:
            emit("info", f"因子计算 {i}/{n}", phase="因子矩阵", detail=f"最新：{fid}",
                 metrics={"进度": f"{int(i / n * 100)}%"})

    fm, md = compute_factor_matrix(panel, registry, on_progress=_progress)
    factor_ids = registry.ids()[:max_factors] if max_factors else registry.ids()

    style_cols: list[str] = []
    if cfg.neutralize:
        # 风格代理（缺真实市值/行业 PIT，用 log 成交额/成交量近似 size/liquidity，见 DATA_GAP）。
        fm["_sty_lnamt"] = np.log1p(pd.to_numeric(fm["amount"], errors="coerce").clip(lower=0))
        fm["_sty_lnvol"] = np.log1p(pd.to_numeric(fm["volume"], errors="coerce").clip(lower=0))
        style_cols = ["_sty_lnamt", "_sty_lnvol"]
    for fid in factor_ids:
        events.check_cancel()
        z = standardize_cross_section(fm, fid)
        if cfg.neutralize:
            fm[fid + "_rawz"] = z
            fm[fid + "_z"] = z
            fm[fid + "_z"] = neutralize(fm, fid + "_z", style_cols)
        else:
            fm[fid + "_z"] = z
    return {
        "_fm": fm,
        "factor_ids": factor_ids,
        "metadata": md.to_dict("records"),
        "n_factors": len(factor_ids),
        "neutralized": bool(cfg.neutralize),
        "neutralize_style": style_cols,
        "neutralize_style_sources": {"_sty_lnamt": "成交额代理(DATA_GAP)", "_sty_lnvol": "成交量代理(DATA_GAP)"},
        "action_space_note": "因子 DSL 见 alphaforge/core/factors/dsl.py",
    }


def _single_factor_eval(fm, registry, cfg, factor_ids, buy_times, rep_buy, rep_sell, plan, sell_postpone, counter) -> dict:
    """对每个因子跑 36 组合（美股 T+0 结算锚点），按 |rank_ic| 排名。"""
    from alphaforge.core.backtest.combos import heatmap_matrix, run_36_combo

    sell_date_map = plan.sell_date_map if plan is not None else None
    sell_minute = plan.sell_minute if plan is not None else None
    n_combos = len(buy_times) * len(buy_times) * max(1, len(cfg.backtest.top_quantiles))

    factors_out: dict = {}
    ranking: list[dict] = []
    for fid in factor_ids:
        col = fid + "_z"
        if col not in fm.columns:
            continue
        spec = registry.spec(fid)
        res = run_36_combo(fm, col, buy_times, buy_times, cfg.backtest.top_quantiles,
                           direction=spec.default_direction, sell_postpone=sell_postpone,
                           cost=cfg.cost.to_model(), sell_date_map=sell_date_map, sell_minute=sell_minute)
        if counter is not None:
            counter.add("single_factor_combos", n_combos)
        rk = [r["rank_ic"] for r in res["ic_table"] if r["rank_ic"] is not None]
        rep_combo = next((c for c in res["combo_summary"] if c["buy_time"] == rep_buy
                          and c["sell_time"] == rep_sell and c["top_quantile"] == 0.10), None)
        overall = {
            "rank_ic_mean": round(float(np.mean(rk)), 6) if rk else None,
            "icir_mean": round(float(np.nanmean([r["icir"] for r in res["ic_table"] if r["icir"] is not None])), 6) if rk else None,
            "abs_ic_mean": round(float(np.mean(np.abs(rk))), 6) if rk else None,
            "net_return_top10_repr": (rep_combo or {}).get("net_mean_return"),
            "net_sharpe_top10_repr": (rep_combo or {}).get("net_sharpe"),
            "cost_bps": res["cost"].get("roundtrip_bps") if isinstance(res.get("cost"), dict) else None,
        }
        factors_out[fid] = {
            "meta": spec.as_dict(),
            "overall": overall,
            "ic_table": res["ic_table"],
            "ic_timeseries_repr": res["ic_timeseries"].get(f"{rep_buy}->{rep_sell}", []),
            # IC/收益热力图（买点×卖点）：GUI 单因子视图据此渲染热力图（移植自 mfa._single_factor_eval）。
            # net_return 为扣成本净收益，ic 直接由 ic_table 透视，避免再调一次 heatmap_matrix。
            "heatmaps": {
                "return_top10": heatmap_matrix(res["combo_summary"], 0.10, "mean_return"),
                "net_return_top10": heatmap_matrix(res["combo_summary"], 0.10, "net_mean_return"),
                **{f"return_top{int(q * 100)}": heatmap_matrix(res["combo_summary"], q, "mean_return")
                   for q in cfg.backtest.top_quantiles if q != 0.10},
                "ic": _ic_heatmap(res["ic_table"]),
            },
            "combo_summary": res["combo_summary"],
        }
        ranking.append({"factor_id": fid, "category": spec.category, "horizon_class": spec.horizon_class,
                        "rank_ic": overall["rank_ic_mean"], "icir": overall["icir_mean"]})
    ranking.sort(key=lambda r: abs(r["rank_ic"] or 0), reverse=True)
    return {"factors": factors_out, "ranking": ranking,
            "eval_combo_repr": {"buy_time": rep_buy, "sell_time": rep_sell},
            "settlement": (plan.as_dict() if plan is not None else None),
            "caveat": "美股 T+0 结算锚点（当日卖出映射 + 卖点分钟）；设计文档无实测值，以下为合成数据复现结果。"}


def _ic_heatmap(ic_table: list[dict]) -> dict:
    """把 ic_table 透视成买点×卖点 RankIC 热力图（移植自 mfa._ic_heatmap）。"""
    buys = sorted({r["buy_time"] for r in ic_table})
    sells = sorted({r["sell_time"] for r in ic_table})
    lookup = {(r["buy_time"], r["sell_time"]): r.get("rank_ic") for r in ic_table}
    return {"buy_times": buys, "sell_times": sells,
            "matrix": [[lookup.get((b, s)) for s in sells] for b in buys], "value_key": "rank_ic"}


def _governance(fm, registry, single, factor_ids, cfg, rep_buy, rep_sell, counter) -> dict:
    """治理门控：no-lookahead + 每因子 NW p → BH-FDR + DSR(净, n_trials=counter.total) + walk_forward_ic + hard_gate。"""
    from alphaforge.core.backtest.significance import newey_west_mean_t
    from alphaforge.core.governance.gates import bh_fdr, deflated_sharpe, pbo_combos
    from alphaforge.core.governance.leakage import no_lookahead_test
    from alphaforge.core.governance.protocol import walk_forward_ic
    from alphaforge.kernel.guardrails.gates import hard_gate

    n_trials = counter.total
    leak = no_lookahead_test(fm, registry, factor_ids[:8])

    fid_p: list[tuple[str, float]] = []
    tstat_rows, dsr_list = [], []
    abs_ic: dict[str, float] = {}
    for fid in factor_ids:
        f = single["factors"].get(fid, {}) if isinstance(single, dict) else {}
        recs = f.get("ic_timeseries_repr", [])
        rk = [r["rank_ic"] for r in recs if r.get("rank_ic") is not None]
        abs_ic[fid] = abs((f.get("overall", {}) or {}).get("rank_ic_mean") or 0)
        if len(rk) > 2:
            nw = newey_west_mean_t(np.asarray(rk))
            if nw["p_nw"] is not None:
                fid_p.append((fid, nw["p_nw"]))
                tstat_rows.append({"factor_id": fid, "ic_tstat": nw["t_nw"], "p_value": round(nw["p_nw"], 5)})
        cs = [c for c in f.get("combo_summary", [])
              if c["buy_time"] == rep_buy and c["sell_time"] == rep_sell and c["top_quantile"] == 0.10]
        if cs and cs[0].get("net_sharpe") is not None:
            d = deflated_sharpe(cs[0]["net_sharpe"] / np.sqrt(252), cs[0].get("n", 0), n_trials)
            dsr_list.append({"factor_id": fid, **d})

    fdr = bh_fdr([p for _, p in fid_p], alpha=cfg.agent.fdr_alpha)
    fdr_pass = {fid_p[i][0]: bool(rej) for i, rej in enumerate(fdr.get("rejected", []))}
    gated = sorted([fid for fid in factor_ids if fdr_pass.get(fid)],
                   key=lambda x: abs_ic.get(x, 0), reverse=True)

    # PBO（用 IC 序列代理 PnL）
    combo_returns: dict[str, list] = {}
    for fid in factor_ids:
        recs = single["factors"].get(fid, {}).get("ic_timeseries_repr", []) if isinstance(single, dict) else []
        s = [r["rank_ic"] for r in recs if r.get("rank_ic") is not None]
        if len(s) >= 8:
            combo_returns[fid] = s
    pbo = pbo_combos(combo_returns) if combo_returns else {"pbo": None}
    pbo["note"] = "PBO 用 IC 序列代理 PnL（净 PnL 逐期序列待暴露）。"

    # 对入选 top 因子做 purged walk-forward 样本外 IC
    top_for_oos = gated[0] if gated else (max(abs_ic, key=abs_ic.get) if abs_ic else None)
    oos = {}
    if top_for_oos:
        col = top_for_oos + "_z" if (top_for_oos + "_z") in fm.columns else top_for_oos
        oos = {"factor": top_for_oos, **walk_forward_ic(fm, col, rep_buy, rep_sell, n_folds=4, embargo=1)}

    # 不可放松的 hard_gate（对 top 因子）：DSR + FDR + RankIC 下限，阈值固化常量。
    hg = None
    if top_for_oos:
        tf = single["factors"].get(top_for_oos, {}) if isinstance(single, dict) else {}
        cs = [c for c in tf.get("combo_summary", [])
              if c["buy_time"] == rep_buy and c["sell_time"] == rep_sell and c["top_quantile"] == 0.10]
        sharpe = (cs[0]["net_sharpe"] / np.sqrt(252)) if (cs and cs[0].get("net_sharpe") is not None) else 0.0
        n_obs = int(cs[0].get("n", 0)) if cs else 0
        rank_ic = oos.get("oos_ic_mean")
        hg = _safe("hard_gate", lambda: hard_gate(
            sharpe=float(sharpe), n_obs=n_obs, n_trials=n_trials,
            pvalues=[p for _, p in fid_p] or None, rank_ic=rank_ic))

    return {
        "no_lookahead": leak,
        "fdr": {**fdr, "tstats": tstat_rows, "metric": "newey_west_p"},
        "dsr": dsr_list, "pbo": pbo,
        "n_trials_global": n_trials, "trial_counter": counter.as_dict(),
        "oos_walk_forward": oos, "hard_gate": hg,
        "gated_top_factors": gated, "n_gated": len(gated),
        "note": ("硬门控用 FDR(NW) 通过（多重检验校正后仍显著），按 |IC| 排序选 top_fid；hard_gate 阈值固化不可放松；"
                 "DSR/PBO 作诊断（短样本 + 千量级 n_trials 撑不起渐近假设）。"),
    }


def _significance(fm, top_fid, rep_buy, rep_sell, plan, sell_postpone) -> dict:
    """对 top 因子在代表组合上做 Newey-West HAC + Fama-MacBeth（美股 T+0 前向收益）。"""
    from alphaforge.core.backtest.significance import factor_significance
    from alphaforge.core.governance.sealed import _forward_ret_frame

    sell_date_map = plan.sell_date_map if plan is not None else None
    sell_minute = plan.sell_minute if plan is not None else None
    fcol = top_fid + "_z" if (top_fid + "_z") in fm.columns else top_fid
    fwd = _forward_ret_frame(fm, rep_buy, rep_sell, sell_date_map=sell_date_map, sell_minute=sell_minute)
    fbuy = fm.loc[fm["minute"].eq(rep_buy), ["trade_date", "symbol", fcol]].drop_duplicates(["trade_date", "symbol"])
    merged = fbuy.merge(fwd, on=["trade_date", "symbol"], how="inner")
    merged = merged[merged["buy_ok"].fillna(False)].rename(columns={fcol: "f", "fwd_ret": "r"})
    out = factor_significance(merged, "f", "r", rep_buy, rep_sell)
    out["factor"] = top_fid
    return out


def _portfolio(fm, registry, cfg, top_fid, rep_buy, rep_sell, plan, sell_postpone) -> dict:
    """top 因子的 等权/rank/score 组合对比 + 换手惩罚（美股 T+0）。"""
    from alphaforge.core.backtest.portfolio import portfolio_compare

    spec = registry.spec(top_fid)
    col = top_fid + "_z" if (top_fid + "_z") in fm.columns else top_fid
    out = portfolio_compare(fm, col, rep_buy, rep_sell, top_quantile=0.10,
                            direction=spec.default_direction, sell_postpone=sell_postpone,
                            cost=cfg.cost.to_model(),
                            sell_date_map=(plan.sell_date_map if plan is not None else None),
                            sell_minute=(plan.sell_minute if plan is not None else None))
    out.update({"factor_id": top_fid, "mechanism": spec.mechanism, "formula": spec.formula})
    return out


def _attach_beta_column(fm, cfg, index_code=None):
    """把市场 beta 作为风格列 _sty_beta 合并进因子矩阵（按 symbol-date 广播到分钟）。返回 (fm, meta)。

    beta 由 risk_model.compute_rolling_beta（滚动 PIT 回归 + 截面中位数填补）给出，恒无 NaN。
    若 fm 已含 _sty_beta（前置阶段已挂）则直接复用，不重复计算。
    移植自 mfa._attach_beta_column；合成数据上 risk_model 失败时返回 {attached: False, error}，调用方据此降级。
    """
    from alphaforge.providers.data.risk_model import compute_rolling_beta

    if "_sty_beta" in fm.columns:
        return fm, {"attached": True, "cached_in_fm": True}
    dates_fm = sorted(fm["trade_date"].unique())
    syms_fm = sorted(fm["symbol"].unique())
    if not dates_fm or not syms_fm:
        return fm, {"attached": False, "reason": "空面板"}
    try:
        bt = compute_rolling_beta(cfg, syms_fm, dates_fm, index_code=index_code)
    except Exception as e:  # noqa: BLE001
        return fm, {"attached": False, "error": str(e)}
    merged = fm.merge(bt[["symbol", "trade_date", "beta"]].rename(columns={"beta": "_sty_beta"}),
                      on=["symbol", "trade_date"], how="left")
    hit = float(merged["_sty_beta"].notna().mean()) if len(merged) else 0.0
    merged["_sty_beta"] = merged["_sty_beta"].fillna(1.0)   # 兜底；compute_rolling_beta 已补全，正常 hit≈1
    if hit <= 0.0:
        return fm, {"attached": False, "reason": "beta 合并命中为 0（数据缺口）", "merge_hit_ratio": 0.0}
    meta = {"attached": True, "index_code": index_code or cfg.market.benchmark,
            "imputed_ratio": round(float(bt["beta_imputed"].mean()), 4) if "beta_imputed" in bt.columns else None,
            "merge_hit_ratio": round(hit, 4)}
    return merged, meta


def _attach_pc_columns(fm, cfg):
    """把统计协方差方向(PCA)载荷作为风格列 _sty_pc1.._sty_pcK 合并进面板。返回 (fm, pc_cols, meta)。

    载荷由 risk_model.compute_statistical_loadings（trailing PIT PCA + 周期重估前向填充 + 填 0）给出，恒无 NaN。
    统计 PC 非基本面行业/市值（DATA_GAP）；仅作市场状态/压力测试诊断。移植自 mfa._attach_pc_columns。
    """
    from alphaforge.providers.data.risk_model import compute_statistical_loadings

    dates_fm = sorted(fm["trade_date"].unique())
    syms_fm = sorted(fm["symbol"].unique())
    if not dates_fm or not syms_fm:
        return fm, [], {"attached": False, "reason": "空面板"}
    try:
        ld, meta = compute_statistical_loadings(cfg, syms_fm, dates_fm)
    except Exception as e:  # noqa: BLE001
        return fm, [], {"attached": False, "error": str(e)}
    if not meta.get("available"):
        return fm, [], {**meta, "attached": False}
    pc_src = [c for c in ld.columns if c.startswith("pc")]
    pc_cols = [f"_sty_{c}" for c in pc_src]
    ren = {c: f"_sty_{c}" for c in pc_src}
    merged = fm.merge(ld[["symbol", "trade_date", *pc_src]].rename(columns=ren),
                      on=["symbol", "trade_date"], how="left")
    for c in pc_cols:
        merged[c] = merged[c].fillna(0.0)   # 兜底；compute_statistical_loadings 已填 0，正常无缺
    return merged, pc_cols, {**meta, "attached": True, "pc_cols": pc_cols}


def _market_state(fm, single, cfg=None) -> dict:
    """逐日 regime + 对 top 因子的 regime-conditioned IC + 脆弱性诊断 + 统计 PCA 载荷诊断（GUI market_state）。"""
    from alphaforge.core.state.regime import (
        daily_market_state,
        regime_conditioned_ic,
        regime_fragility,
    )

    state = daily_market_state(fm)
    top = single.get("ranking", [{}])[0].get("factor_id") if isinstance(single, dict) and single.get("ranking") else None
    cond: dict = {}
    frag: dict = {}
    if top and isinstance(single, dict):
        recs = single["factors"].get(top, {}).get("ic_timeseries_repr", [])
        by_vol = regime_conditioned_ic(recs, state, "vol_regime")
        by_trend = regime_conditioned_ic(recs, state, "trend_regime")
        cond = {"factor": top, "by_vol_regime": by_vol, "by_trend_regime": by_trend}
        frag = {"vol_regime": regime_fragility(by_vol), "trend_regime": regime_fragility(by_trend)}
    # 统计协方差方向(PCA)谱诊断：把每锚点 MP 信号数/有效股票数/q=N/T 透出供 GUI market_state 渲染。
    # 合成数据上 risk_model 可能失败/不可用，_safe 降级为 {attached: False, ...}，不影响 state 主体。
    pca_meta: dict = {"attached": False, "reason": "未提供 cfg"}
    if cfg is not None:
        out = _safe("market_state_pca", lambda: _attach_pc_columns(fm, cfg))
        if isinstance(out, tuple) and len(out) == 3:
            _fm2, pc_cols, pca_meta = out
            pca_meta = {**pca_meta, "n_pc": len(pc_cols)}
        elif _is_err(out):
            pca_meta = {"attached": False, "error": out.get("error")}
    return {"daily_state": state.round(6).to_dict("records"),
            "regime_conditioned_ic": cond, "regime_fragility": frag,
            "statistical_pca": pca_meta,
            "note": "仅 regime+tod 进入调权，其余作诊断；统计 PCA 为数据驱动协动（非行业/市值，DATA_GAP）。"}


def _benchmark_daily_returns(fm, benchmark, rep_buy, rep_sell, plan) -> pd.Series:
    """基准日收益序列（index=trade_date）。基准标的在面板内则取其逐日收益，否则用全池等权日均收益代理。"""
    df = fm[["symbol", "trade_date", "minute", "minute_index", "close_adj"]].copy()
    last = df.sort_values(["symbol", "trade_date", "minute_index"]).groupby(["symbol", "trade_date"]).tail(1)
    if benchmark in set(last["symbol"].unique()):
        bench = last[last["symbol"] == benchmark].sort_values("trade_date")
        s = pd.to_numeric(bench["close_adj"], errors="coerce").pct_change()
        s.index = bench["trade_date"].to_numpy()
        return s.dropna()
    daily = last.groupby("trade_date")["close_adj"].mean().sort_index()
    return daily.pct_change().dropna()


def _alpha_beta(fm, registry, cfg, top_fid, state, benchmark, rep_buy, rep_sell, plan, sell_postpone) -> dict:
    """对 top 因子做 alpha/beta 归因（research 段，净收益）+ 容量曲线 + regime 脆弱性聚合。

    归因前在 research 段挂真实滚动 beta（_sty_beta），使 alpha_beta_decompose 用真实 beta 暴露；
    并给出 beta 中性化后的 IC 塌缩（ic_collapse）。risk_model 在合成数据上失败时经 _safe 降级，
    归因仍以纯收益拟合写出，并在 beta_meta 标注降级原因（要求 6）。"""
    from alphaforge.core.backtest.attribution import alpha_beta_decompose
    from alphaforge.core.backtest.capacity import capacity_curve
    from alphaforge.core.backtest.portfolio import build_portfolio
    from alphaforge.core.factors.normalize import neutralize
    from alphaforge.core.governance.protocol import physical_split
    from alphaforge.core.governance.sealed import evaluate_factor_ic, split_windows

    spec = registry.spec(top_fid) if top_fid in registry.ids() else None
    direction = spec.default_direction if spec else 1
    col = top_fid + "_z" if (top_fid + "_z") in fm.columns else top_fid

    windows = split_windows(fm)
    research, _holdout = physical_split(fm, windows.sealed[0])
    research_empty = research.empty
    seg_base = research if not research_empty else fm
    seg_label = ("research（train+val，封闭段已排除）" if not research_empty
                 else "full_sample（research 段为空，含封闭段，谨慎解读）")
    bench = _benchmark_daily_returns(fm, benchmark, rep_buy, rep_sell, plan)

    sdm = plan.sell_date_map if plan is not None else None
    smin = plan.sell_minute if plan is not None else None

    # 在归因段挂真实滚动 beta（PIT），供 alpha_beta_decompose 用真实 beta 暴露 + 后续 beta 中性化 IC 塌缩。
    # 丢弃可能继承的全样本 _sty_beta，统一按本段日期重算回填完整 meta；risk_model 失败则 _safe 降级。
    seg_base = seg_base.drop(columns=["_sty_beta"], errors="ignore")
    _ab = _safe("alpha_beta_attach_beta", lambda: _attach_beta_column(seg_base, cfg))
    if isinstance(_ab, tuple) and len(_ab) == 2:
        seg_base, beta_meta = _ab
    else:
        beta_meta = {"attached": False, "error": (_ab or {}).get("error") if isinstance(_ab, dict) else "beta 挂载降级"}

    port_attr = {"available": False, "reason": "research 段组合为空"}
    capacity = {"available": False, "reason": "无组合权重"}
    bp = None
    if col in seg_base.columns:
        bp = build_portfolio(seg_base, col, rep_buy, rep_sell, top_quantile=0.10, direction=direction,
                             scheme="rank", sell_postpone=sell_postpone, cost=cfg.cost.to_model(),
                             return_weights=True, sell_date_map=sdm, sell_minute=smin)
        daily = bp.get("daily") or []
        if daily:
            net = pd.Series({r["trade_date"]: r["net_realized"] for r in daily})
            port_attr = alpha_beta_decompose(net, bench, segment=seg_label)
        # 容量曲线：用全市场 ADV 乐观上界（无分钟级 ADV，DATA_GAP）作流动性，复用同一次回测权重。
        if bp.get("weights"):
            liq = _trailing_liquidity(seg_base, cfg)
            capacity = _safe("capacity", lambda: capacity_curve(
                bp["weights"], bp.get("daily") or [], liq, cfg.cost.to_model(), segment=seg_label,
                impact_coefs=[cfg.capacity.impact_coef], aum_grid=cfg.capacity.aum_grid,
                max_participation=cfg.capacity.max_participation,
                can_cross=bool(bp.get("cross_avoids_roundtrip", rep_buy == rep_sell))))

    # beta 中性化后 IC 塌缩（factor 层描述性）：从 _rawz/_z 出发分别对 style / style+beta 中性化对比。
    ic_collapse = {"available": False, "reason": "无 beta 列或基准因子列"}
    base_raw = (top_fid + "_rawz") if (top_fid + "_rawz") in seg_base.columns else (col if col in seg_base.columns else None)
    if beta_meta.get("attached") and base_raw and "_sty_beta" in seg_base.columns:
        try:
            style_cols = [c for c in ("_sty_lnamt", "_sty_lnvol") if c in seg_base.columns]
            tmp = seg_base.copy()
            tmp["__zs"] = neutralize(tmp, base_raw, style_cols) if style_cols else tmp[base_raw]
            tmp["__zb"] = neutralize(tmp, base_raw, style_cols + ["_sty_beta"])
            ic_style = evaluate_factor_ic(tmp, "__zs", rep_buy, rep_sell, sell_date_map=sdm, sell_minute=smin).get("rank_ic")
            ic_beta = evaluate_factor_ic(tmp, "__zb", rep_buy, rep_sell, sell_date_map=sdm, sell_minute=smin).get("rank_ic")
            ratio = (round(abs(ic_beta) / abs(ic_style), 3)
                     if ic_style is not None and abs(ic_style) > 1e-9 and ic_beta is not None else None)
            ic_collapse = {"available": True,
                           "ic_style_neutralized": (round(float(ic_style), 5) if ic_style is not None else None),
                           "ic_style_plus_beta_neutralized": (round(float(ic_beta), 5) if ic_beta is not None else None),
                           "collapse_ratio": ratio, "beta_meta": beta_meta,
                           "note": "beta 中性化后 |IC| 相对 style 中性化 |IC| 的比；偏低提示信号多来自市场暴露。"}
        except Exception as e:  # noqa: BLE001
            ic_collapse = {"available": False, "reason": f"beta 中性化 IC 失败：{e}"}

    frag = (state or {}).get("regime_fragility") if isinstance(state, dict) else {}
    pa_ok = bool(port_attr.get("available"))
    if pa_ok:
        headline = "Alpha/Beta 归因：" + ("疑似 beta 伪 alpha" if port_attr.get("pseudo_alpha_suspected")
                                          else ("存在独立 alpha 证据" if port_attr.get("residual_alpha_significant") else "证据中性"))
        verdict = port_attr.get("verdict", "")
        level = port_attr.get("level", "info")
    else:
        headline = "Alpha/Beta 归因：样本不足"
        verdict = port_attr.get("detail") or port_attr.get("reason") or "research 段样本不足，归因未下判定。"
        level = "info"
    beta_note = "" if beta_meta.get("attached") else f" 注：beta 挂载降级（{beta_meta.get('error') or beta_meta.get('reason')}），归因以纯收益拟合。"
    return {
        "factor": top_fid,
        "portfolio_attribution": port_attr,
        "ic_collapse": ic_collapse,
        "beta_meta": beta_meta,
        "capacity": capacity,
        "regime_fragility": frag or {},
        "headline": headline, "verdict": verdict, "level": level,
        "note": ("归因在 research 段（封闭段已排除）用净收益拟合 beta；beta 仅相对单一基准、容量为假设冲击下的近似区间，"
                 "均非真实行业/市值多因子风险模型（DATA_GAP）。" + beta_note),
    }


def _trailing_liquidity(panel, cfg) -> dict:
    """trailing ADV + 波动率（按 (symbol, trade_date) 全市场成交额近似，DATA_GAP 乐观上界）。

    返回 {"adv": {(symbol, date): adv}, "vol": {(symbol, date): sigma}}，与 capacity_curve 的消费契约一致。
    用每日成交额滚动均值（shift(1) 保 PIT）作 ADV，日度收益滚动 std 作 sigma。
    """
    df = panel[["symbol", "trade_date", "minute_index", "close_adj", "amount"]].copy()
    last = df.sort_values(["symbol", "trade_date", "minute_index"]).groupby(["symbol", "trade_date"]).tail(1)
    day_amt = df.groupby(["symbol", "trade_date"])["amount"].sum().reset_index()
    last = last.merge(day_amt.rename(columns={"amount": "day_amount"}), on=["symbol", "trade_date"], how="left")
    last = last.sort_values(["symbol", "trade_date"])
    w = int(getattr(cfg.capacity, "adv_window", 20))
    g = last.groupby("symbol", sort=False)
    last["adv"] = g["day_amount"].apply(lambda s: s.rolling(w, min_periods=2).mean().shift(1)).reset_index(level=0, drop=True)
    last["ret"] = g["close_adj"].pct_change()
    last["sigma"] = g["ret"].apply(lambda s: s.rolling(w, min_periods=2).std().shift(1)).reset_index(level=0, drop=True)
    adv_map: dict = {}
    vol_map: dict = {}
    for _, r in last.iterrows():
        key = (r["symbol"], r["trade_date"])
        if pd.notna(r["adv"]) and float(r["adv"]) > 0:
            adv_map[key] = float(r["adv"])
        if pd.notna(r["sigma"]) and float(r["sigma"]) > 0:
            vol_map[key] = float(r["sigma"])
    return {"adv": adv_map, "vol": vol_map,
            "note": "ADV 为全市场日成交额滚动均值（无分钟级 ADV，DATA_GAP 乐观上界）；sigma 为日度收益滚动 std。"}


def _discovery(fm, registry, cfg, run_id, rep_buy, rep_sell, counter, ledger, gate) -> dict:
    """密封发现循环（sealed-once：ledger + gate 强制封闭段一次性消费）。"""
    from alphaforge.kernel.search.discovery import DiscoveryConfig, run_discovery

    libpath = str(RUNS_DIR / run_id / "alpha_cards.jsonl")
    dc = DiscoveryConfig(n_trials=cfg.agent.discovery_trials, candidates_per_call=cfg.agent.candidates_per_round,
                         buy_time=rep_buy, sell_time=rep_sell)
    return run_discovery(fm, registry, cfg.agent, dc, libpath, run_id=run_id, counter=counter,
                         ledger=ledger, gate=gate)


def _group_combo(fm, registry, cfg, rep_buy, rep_sell, counter, use_llm, ledger, gate) -> dict:
    """GRPO 群体组合搜索（sealed-once：ledger + gate 强制前沿封闭评估一次性消费）。"""
    from alphaforge.kernel.search.group_search import run_group_search

    return run_group_search(
        fm, registry, cfg, rep_buy, rep_sell,
        max_rounds=cfg.agent.combo_max_rounds, per_lens=cfg.agent.per_lens, n_lenses=cfg.agent.n_lenses,
        patience=6, max_candidates=300, use_llm=use_llm, model=cfg.agent.model, counter=counter,
        search_mode=cfg.agent.search_mode, reward_mode=cfg.agent.reward_mode,
        mcts_c_puct=cfg.agent.mcts_c_puct, mcts_max_combo=cfg.agent.mcts_max_combo,
        ledger=ledger, gate=gate)


def _agent_search(fm, registry, cfg, factor_ids, rep_buy, rep_sell, plan) -> dict:
    """因子搜寻 Agent：在基因子上提议变体 → 预筛 → 评估 IC → 留优迭代 → 方向归一组合。

    结算锚点（sell_date_map/sell_minute）经 FactorSearchAgent 注入，IC 评估走美股 T+0 口径
    （要求 4，与单因子阶段一致）。移植自 mfa._agent_search。"""
    from alphaforge.kernel.search.loop import FactorSearchAgent

    sdm = plan.sell_date_map if plan is not None else None
    smin = plan.sell_minute if plan is not None else None
    base_cols = [fid + "_z" for fid in factor_ids if (fid + "_z") in fm.columns]
    agent = FactorSearchAgent(cfg.agent, rep_buy, rep_sell, sell_date_map=sdm, sell_minute=smin)
    return agent.search(fm, registry, base_cols, max_rounds=cfg.agent.max_rounds, mode="search")


def _combo_source(combo) -> str:
    """组合来源标签：MCTS（grpo_mcts，或 both 且胜者为 mcts）否则 GRPO。供交易动画/AB 实验统一标注。"""
    if not isinstance(combo, dict):
        return "GRPO"
    cmp = combo.get("comparison")
    if cmp and cmp.get("grpo") and cmp.get("grpo_mcts"):
        return "MCTS" if cmp.get("winner") == "grpo_mcts" else "GRPO"
    return "MCTS" if (combo.get("config", {}) or {}).get("search_mode") == "grpo_mcts" else "GRPO"


def _combo_sources(combo) -> list[tuple[str, list[dict]]]:
    """按来源拆分前沿组合：both 模式分别给出 (GRPO, 前沿) 与 (MCTS, 前沿)，单模式给出 (胜者, 前沿)。"""
    if not isinstance(combo, dict):
        return []
    cmp = combo.get("comparison") or {}
    if cmp.get("grpo") and cmp.get("grpo_mcts"):
        out = []
        for src, key in (("GRPO", "grpo"), ("MCTS", "grpo_mcts")):
            front = (cmp.get(key) or {}).get("pareto_front") or []
            if front:
                out.append((src, front))
        if out:
            return out
    return [(_combo_source(combo), combo.get("pareto_front") or [])]


def _dedup_combos(sourced: list[tuple[str, list[dict]]], per_src: int) -> list[tuple[str, dict]]:
    """跨来源去重，保留首次出现；每来源取前 per_src 个。去重键与引擎归档同口径
    （因子集合 + 组合方式 + 方向 signs + 四舍五入系数 coeffs）。"""
    seen: set = set()
    flat: list[tuple[str, dict]] = []
    for src, front in sourced:
        taken = 0
        for c in front:
            if taken >= per_src:
                break
            if not c.get("factors"):
                continue
            key = (frozenset(c.get("factors") or []), c.get("op", "linear"),
                   tuple(sorted((c.get("signs") or {}).items())),
                   tuple(sorted((k, round(float(v), 2)) for k, v in (c.get("coeffs") or {}).items())))
            if key in seen:
                continue
            seen.add(key)
            flat.append((src, c))
            taken += 1
    return flat


def _pick_combos(combo, per_src: int | None = None) -> list[tuple[str, dict]]:
    """统一选取要展示/回测的组合：默认 both 模式 GRPO/MCTS 各取 top2、单模式胜者 top3，跨来源去重。"""
    sourced = _combo_sources(combo)
    if per_src is None:
        per_src = 2 if len(sourced) > 1 else 3
    return _dedup_combos(sourced, per_src)


def _combo_coeffs_z(c: dict, columns) -> dict:
    """把组合候选里以原始因子名为键的 coeffs 重建为 _z 后缀列名键（_compose 按列名查权重）。
    与 group_search 打分/封闭段评估同口径；缺省系数 1.0，避免交易回放/实验等权漂移。"""
    raw = c.get("coeffs") or {}
    return {f + "_z": float(raw.get(f, 1.0)) for f in (c.get("factors") or []) if (f + "_z") in columns}


def _trade_tapes(fm, registry, cfg, gated, ranking, combo, rep_buy, rep_sell, plan, sell_postpone) -> dict:
    """多策略交易动画选择卡：单因子（过门控/最强，去重）+ GRPO/MCTS 组合（各来源 Pareto 前沿），
    各还原逐日逐票 买入→持有→次日卖出 序列；美股 T+0 经 sell_date_map/sell_minute 注入（要求 4）。
    移植自 mfa._trade_tapes，按 AlphaForge 结算口径与 _compose 接口适配。"""
    from alphaforge.core.backtest.combos import capture_trade_tape
    from alphaforge.kernel.search.group_search import _compose

    name_map = dict(zip(fm["symbol"], fm["name"])) if "name" in fm.columns else {}
    cost = cfg.cost.to_model()
    sdm = plan.sell_date_map if plan is not None else None
    smin = plan.sell_minute if plan is not None else None
    tapes: list[dict] = []

    # 单因子：展示全部过门控（有效）因子，不足时以 |IC| 最强补足；去重，上限 12。
    single_ids = list(dict.fromkeys((gated or []) + [r["factor_id"] for r in (ranking or [])]))[:12]
    for fid in single_ids:
        if (fid + "_z") not in fm.columns or fid not in registry.ids():
            continue
        spec = registry.spec(fid)
        try:
            t = capture_trade_tape(fm, fid + "_z", rep_buy, rep_sell, 0.10, direction=spec.default_direction,
                                   sell_postpone=sell_postpone, name_map=name_map, cost=cost,
                                   sell_date_map=sdm, sell_minute=smin)
        except Exception as e:  # noqa: BLE001
            log.warning("单因子交易序列失败 %s：%s", fid, e)
            continue
        t.update({"factor_id": fid, "mechanism": spec.mechanism, "formula": spec.formula})
        tapes.append({"id": f"single:{fid}", "label": f"{fid}（{spec.category}）",
                      "kind": "single", "tape": t})

    # 组合：展示找到的全部有效组合（每来源 Pareto 前沿 up to 10），各自标来源、跨来源去重。
    for src, c in _pick_combos(combo, per_src=10):
        cols = [f + "_z" for f in c.get("factors", []) if (f + "_z") in fm.columns]
        if len(cols) < 2:
            continue
        signs = {f + "_z": (c.get("signs") or {}).get(f, registry.spec(f).default_direction)
                 for f in c["factors"] if (f + "_z") in fm.columns and f in registry.ids()}
        coeffs = _combo_coeffs_z(c, fm.columns)   # 与前沿表/实验/封闭段同口径按系数加权，避免回放等权漂移
        ccol = "__combo_tape"
        try:
            fm[ccol] = _compose(fm, cols, signs, c.get("op", "linear"), coeffs)
            t = capture_trade_tape(fm, ccol, rep_buy, rep_sell, 0.10, direction=1,
                                   sell_postpone=sell_postpone, name_map=name_map, cost=cost,
                                   sell_date_map=sdm, sell_minute=smin)
        except Exception as e:  # noqa: BLE001
            log.warning("组合交易序列失败 %s：%s", c.get("id"), e)
            continue
        t.update({"factor_id": "+".join(c["factors"]), "mechanism": f"{src} 组合 · {c.get('op', 'linear')}",
                  "formula": " ⊕ ".join(c["factors"])})
        tapes.append({"id": f"combo:{src}:{c.get('id')}",
                      "label": "＋".join(c["factors"]) + f"（{src}·{c.get('op', 'linear')}）",
                      "kind": "combo", "src": src, "tape": t})
    if "__combo_tape" in fm.columns:
        fm.drop(columns="__combo_tape", inplace=True)

    primary = tapes[0] if tapes else None
    bench = _safe("trade_tape_benchmark", lambda: _benchmark_series(fm, rep_buy, rep_sell, sdm, smin))
    if _is_err(bench):
        bench = []
    return {
        "tapes": tapes, "primary_id": (primary or {}).get("id"), "primary_label": (primary or {}).get("label"),
        "benchmark": bench,
        "caliber_version": cfg.caliber_version, "resolution": cfg.resolution,
        "caveat": ("复权价计算收益；美股 T+0 当日卖出，卖出严格依赖买入成立。每个策略可在上方选择卡切换。"
                   "交易动画为长仓回放，含全市场暴露；基准线=全池等权同口径收益，可据此区分因子超额与市场漂移。"
                   "组合搜索优化的是横截面信号，与长仓绝对收益是两个口径。"),
    }


def _benchmark_series(fm, rep_buy, rep_sell, sell_date_map=None, sell_minute=None) -> list[dict]:
    """全池等权 买点 → 卖点 的每日收益，作为交易动画长仓基准（区分因子超额与市场漂移）。
    与各策略 tape 同一买卖时点、同一复权价口径与结算锚点（美股 T+0 当日映射）。"""
    from alphaforge.core.settlement import next_day_map

    buy = fm[fm["minute"].eq(rep_buy)][["trade_date", "symbol", "close_adj"]].rename(columns={"close_adj": "pb"})
    sell = fm[fm["minute"].eq(sell_minute or rep_sell)][["trade_date", "symbol", "close_adj"]].rename(columns={"close_adj": "ps"})
    sdm = sell_date_map or next_day_map(sorted(fm["trade_date"].unique()))
    buy = buy.assign(sell_date=buy["trade_date"].map(sdm))
    m = buy.merge(sell, left_on=["sell_date", "symbol"], right_on=["trade_date", "symbol"], suffixes=("", "_s"))
    m["r"] = m["ps"] / m["pb"] - 1.0
    daily = m.groupby("trade_date")["r"].mean()
    return [{"trade_date": str(d), "ret": float(r)} for d, r in daily.items() if np.isfinite(r)]


def _candidate_comparison(fm, registry, cfg, gated, combo, benchmark, rep_buy, rep_sell, plan, sell_postpone) -> dict:
    """候选对比（research 段、不碰 holdout、不调 counter）；注入 candidate_dossier_fn / compose_fn 重算 callables。"""
    from alphaforge.core.governance.protocol import physical_split
    from alphaforge.core.governance.sealed import split_windows
    from alphaforge.core.report.candidate_comparison import build_candidate_comparison
    from alphaforge.kernel.search.group_search import _compose

    windows = split_windows(fm)
    research, _holdout = physical_split(fm, windows.sealed[0])
    if research.empty:
        return {"available": False, "reason": "research 段为空，跳过候选对比"}
    if research["trade_date"].max() >= windows.sealed[0]:
        return {"available": False, "reason": "research 段触及封闭段，已中止以防泄漏"}

    bench = _benchmark_daily_returns(fm, benchmark, rep_buy, rep_sell, plan)
    pareto = (combo.get("pareto_front") if isinstance(combo, dict) else None) or []
    rt_bps = round(cfg.cost.to_model().roundtrip * 1e4, 2)

    dossier_fn = _make_candidate_dossier_fn(bench, plan, sell_postpone)
    out = build_candidate_comparison(research, registry, cfg, gated, pareto, windows, bench,
                                     rep_buy, rep_sell, rt_bps,
                                     candidate_dossier_fn=dossier_fn, compose_fn=_compose)
    out["available"] = True
    return out


def _make_candidate_dossier_fn(bench, plan, sell_postpone):
    """构造 candidate_dossier_fn：在 research 段对单列因子重算与 alpha_beta 同形状的 mini 尽调 dict。

    输出含 candidate_comparison 排序所需键：portfolio_attribution / ic_collapse / subinterval_stability /
    sampling_robustness / net_sharpe / net_beta / dir_norm_ic / mean_turnover。
    重算引擎注入避免 core 反向依赖 kernel/搜索运行时（铁律）。
    """
    from alphaforge.core.backtest.attribution import alpha_beta_decompose
    from alphaforge.core.backtest.portfolio import build_portfolio
    from alphaforge.core.governance.sealed import evaluate_factor_ic

    sdm = plan.sell_date_map if plan is not None else None
    smin = plan.sell_minute if plan is not None else None

    def _fn(research_fm, col, rep_buy, rep_sell, cfg, windows, bench_unused, direction=1, fwd_all=None, fwd_nl=None):
        bp = build_portfolio(research_fm, col, rep_buy, rep_sell, top_quantile=0.10, direction=direction,
                             scheme="rank", sell_postpone=sell_postpone, cost=cfg.cost.to_model(),
                             fwd_nl=fwd_nl, sell_date_map=sdm, sell_minute=smin)
        summ = bp.get("summary") or {}
        nr = summ.get("net_realized") or {}
        net_sharpe = nr.get("sharpe")
        port_attr = {"available": False, "reason": "无日收益"}
        daily = bp.get("daily") or []
        if daily:
            net = pd.Series({r["trade_date"]: r["net_realized"] for r in daily})
            port_attr = alpha_beta_decompose(net, bench, segment="research（候选对比）")
        # 子区间符号一致性（research 三分各段 IC 同号），作 sampling/subinterval 稳健性代理。
        sub = _subinterval_sign_consistency(research_fm, col, rep_buy, rep_sell, sdm, smin)
        dir_norm_ic = evaluate_factor_ic(research_fm, col, rep_buy, rep_sell,
                                         sell_date_map=sdm, sell_minute=smin).get("rank_ic")
        return {
            "factor": col,
            "portfolio_attribution": port_attr,
            "ic_collapse": {"available": False, "reason": "无 beta 列（候选对比未挂 beta，DATA_GAP）"},
            "subinterval_stability": sub,
            "sampling_robustness": {"available": False, "reason": "候选对比未做分块自助（DATA_GAP）"},
            "capacity": {"available": False, "reason": "候选对比对每候选不评估容量（DATA_GAP）"},
            "statistical_neutralization": {"available": False, "reason": "候选对比未做统计中性化（DATA_GAP）"},
            "decay": {"decay_suspected": None},
            "regime_fragility": {},
            "crowding": {},
            "param_neighborhood": {"available": False, "reason": "候选对比未做参数邻域（DATA_GAP）"},
            "cost_sensitivity": {"available": False, "reason": "候选对比未做成本敏感性（DATA_GAP）"},
            "critic": {"objections": []},
            "net_sharpe": net_sharpe,
            "net_beta": port_attr.get("net_beta") if port_attr.get("available") else None,
            "dir_norm_ic": dir_norm_ic,
            "mean_turnover": summ.get("mean_turnover"),
        }

    return _fn


def _subinterval_sign_consistency(research_fm, col, rep_buy, rep_sell, sdm, smin) -> dict:
    """research 段按交易日三分各段 RankIC 的符号一致性（子区间稳定性代理）。"""
    from alphaforge.core.governance.sealed import evaluate_factor_ic

    dates = sorted(research_fm["trade_date"].unique())
    if len(dates) < 6:
        return {"available": False, "reason": "research 段交易日不足以三分"}
    n = len(dates)
    bounds = [0, n // 3, 2 * n // 3, n]
    ics = []
    for i in range(3):
        lo, hi = dates[bounds[i]], dates[bounds[i + 1] - 1]
        sub = research_fm[(research_fm["trade_date"] >= lo) & (research_fm["trade_date"] <= hi)]
        ic = evaluate_factor_ic(sub, col, rep_buy, rep_sell, sell_date_map=sdm, sell_minute=smin).get("rank_ic")
        if ic is not None and np.isfinite(ic):
            ics.append(float(ic))
    if len(ics) < 2:
        return {"available": False, "reason": "子段 IC 不可估计"}
    signs = {1 if v > 1e-9 else (-1 if v < -1e-9 else 0) for v in ics}
    sign_consistency = len({s for s in signs if s != 0}) <= 1
    return {"available": True, "sign_consistency": bool(sign_consistency),
            "segment_ics": [round(v, 5) for v in ics],
            "weakest_segment_ic": round(min(ics, key=abs), 5),
            "note": "research 段三分子区间 RankIC 同号一致性（子区间稳定性代理）。"}


def _finalize_index(writer, run_id, cfg, start, end, meta, factor_ids, ranking, top_fid,
                    counter, advisor, stage_errors, with_experiments, with_sentiment, note: str | None = None) -> str:
    """写 index.json（summary 摘要 + artifacts 清单）。"""
    _adv_overall = (advisor.get("overall") or {}) if isinstance(advisor, dict) else {}
    artifacts = ["manifest", "data_freshness", "data_quality", "factors", "single_factor",
                 "significance", "trade_tape", "portfolio", "market_state", "alpha_beta", "scorecard",
                 "governance", "agent_search", "discovery", "factor_combo", "factor_export",
                 "candidate_comparison", "dossier_report", "advisor_review"]
    if with_sentiment:
        artifacts = artifacts[:3] + ["news_digest", "fear_greed"] + artifacts[3:]
    if with_experiments:
        artifacts = artifacts + ["experiments/exp1", "experiments/exp2", "experiments/exp3",
                                 "experiments/exp4", "experiments/ablation"]
    summary = {
        "kind": "pipeline",
        "market_id": cfg.market.market_id,
        "range": [start, end],
        "resolution": cfg.resolution,
        "caliber_version": cfg.caliber_version,
        "n_symbols": meta.get("n_symbols"),
        "n_days": meta.get("minute_days_available"),
        "n_factors": len(factor_ids),
        "top_factor": (ranking[0] if ranking else (top_fid if top_fid else None)),
        "n_trials_global": counter.total,
        "trial_counter": counter.as_dict(),
        "advisor_verdict": _adv_overall.get("verdict"),
        "advisor_score": _adv_overall.get("score"),
        "with_experiments": with_experiments,
        "with_sentiment": with_sentiment,
        "n_stage_errors": len(stage_errors),
        "stage_errors": stage_errors,
    }
    if note:
        summary["note"] = note
    writer.write_index({"summary": summary, "artifacts": artifacts, "stage_errors": stage_errors})
    return run_id


def quick_config_run(start: str, end: str, **kw) -> str:
    """便捷入口：用默认配置跑全链路。"""
    return run_pipeline(load_config(), start, end, **kw)
