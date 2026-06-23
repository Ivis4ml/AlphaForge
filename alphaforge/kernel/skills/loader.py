"""load_first_party —— 注册首批一方技能（描述符 + run 闭包）。

描述符从 ``first_party/`` 目录的 SKILL.md / *.yaml 发现并注册（``SkillRegistry.discover``）；
随后为每个技能绑定一个 ``run(inputs, ctx)`` 闭包，闭包把被包装的研究入口经护栏拦截器调用，
使试验计数 / 封闭段门控 / 审计事件均在受治理路径内发生。

依赖约束（§04 / kernel 规则）：本模块属 kernel，凡需要 ``alphaforge.providers`` /
运行时入口的 import 一律【函数内局部 import】（在各 run 闭包内），不在模块顶层引入 providers，
以保持 kernel 顶层对 providers 的零静态依赖。

run 闭包契约：
  - 入参 ``inputs`` 仅取描述符 ``inputs`` 暴露的研究参数（与口径无关）。
  - 入参 ``ctx``（SkillContext）提供 cfg / registry / token / guardrail_context / extra
    （已构建面板等运行设施）。
  - 搜索型（factor_discovery / group_search / mcts_search）把护栏上下文的 counter / gate /
    ledger 透传给被包装入口，使其封闭评估走 sealed_eval_once + 试验计数；评估型 / 接入型
    不透传 counter（不消耗试验预算）。
"""

from __future__ import annotations

import os
from typing import Any

from alphaforge.kernel.io import emit
from alphaforge.kernel.skills.dispatch import SkillContext
from alphaforge.kernel.skills.registry import SkillRegistry

_FIRST_PARTY_DIR = os.path.join(os.path.dirname(__file__), "first_party")


# ---------------------------------------------------------------------------
# run 闭包：每个把对应入口经护栏拦截器（经 ctx 的 GuardrailContext）调用。
# 缺必要运行设施（如 panel / cfg）时返回带 status=skipped 的占位产物，便于离线注册自检
# 不依赖真实数据；真实运行由会话循环注入 ctx.extra。
# ---------------------------------------------------------------------------


def _need(ctx: SkillContext, key: str) -> Any:
    """从 ctx.extra 取运行设施；缺失返回 None。"""
    return ctx.extra.get(key)


def _run_factor_discovery(inputs: dict, ctx: SkillContext) -> dict:
    """密封因子发现：透传 counter / gate / ledger，使封闭评估走受治理一次性路径。"""
    from alphaforge.kernel.search.discovery import DiscoveryConfig, run_discovery

    panel = _need(ctx, "panel")
    registry = _need(ctx, "factor_registry")
    if panel is None or registry is None or ctx.cfg is None:
        return {"status": "skipped", "reason": "缺 panel / factor_registry / cfg（由会话循环注入）"}

    dcfg = DiscoveryConfig(
        n_trials=int(inputs.get("n_trials", 8)),
        candidates_per_call=int(inputs.get("candidates_per_call", 4)),
    )
    g = ctx.guardrail_context()
    return run_discovery(
        panel, registry, ctx.cfg.agent, dcfg,
        library_path=ctx.extra.get("library_path", ""),
        run_id=ctx.run_id, counter=g.counter, ledger=g.ledger, gate=g.gate,
    )


def _run_group_search(inputs: dict, ctx: SkillContext) -> dict:
    """GRPO 组合搜索：透传 counter / gate / ledger。"""
    from alphaforge.kernel.search.group_search import run_group_search

    panel = _need(ctx, "panel")
    registry = _need(ctx, "factor_registry")
    if panel is None or registry is None or ctx.cfg is None:
        return {"status": "skipped", "reason": "缺 panel / factor_registry / cfg（由会话循环注入）"}

    rb, rs = ctx.cfg.representative_combo
    g = ctx.guardrail_context()
    return run_group_search(
        panel, registry, ctx.cfg, rb, rs,
        max_rounds=int(inputs.get("max_rounds", 20)),
        per_lens=int(inputs.get("per_lens", 3)),
        n_lenses=int(inputs.get("n_lenses", 6)),
        search_mode=str(inputs.get("search_mode", "grpo")),
        reward_mode=str(inputs.get("reward_mode", "multi")),
        counter=g.counter, ledger=g.ledger, gate=g.gate,
    )


def _run_mcts_search(inputs: dict, ctx: SkillContext) -> dict:
    """MCTS 树搜索：复用 run_group_search 的 grpo_mcts 模式（mcts 是其内层）。"""
    from alphaforge.kernel.search.group_search import run_group_search

    panel = _need(ctx, "panel")
    registry = _need(ctx, "factor_registry")
    if panel is None or registry is None or ctx.cfg is None:
        return {"status": "skipped", "reason": "缺 panel / factor_registry / cfg（由会话循环注入）"}

    rb, rs = ctx.cfg.representative_combo
    g = ctx.guardrail_context()
    return run_group_search(
        panel, registry, ctx.cfg, rb, rs,
        max_rounds=int(inputs.get("max_rounds", 20)),
        search_mode="grpo_mcts",
        mcts_c_puct=float(inputs.get("mcts_c_puct", 1.4)),
        mcts_max_combo=int(inputs.get("mcts_max_combo", 5)),
        counter=g.counter, ledger=g.ledger, gate=g.gate,
    )


def _run_intraday_react(inputs: dict, ctx: SkillContext) -> dict:
    """单票日内 ReAct：不计入 DSR；不透传 counter。"""
    from alphaforge.kernel.runtime.react_agent import run_react

    if ctx.cfg is None or not inputs.get("symbol"):
        return {"status": "skipped", "reason": "缺 cfg / symbol（由会话循环注入）"}
    run_id = run_react(
        ctx.cfg,
        symbol=str(inputs["symbol"]),
        task=str(inputs.get("task", "")),
        start=str(inputs.get("start", "")),
        end=str(inputs.get("end", "")),
        run_id=ctx.run_id,
        use_llm=bool(inputs.get("use_llm", False)),
        model=inputs.get("model"),
        max_steps=int(inputs.get("max_steps", 9)),
    )
    return {"react_run_id": run_id}


def _run_market_neutral_replay(inputs: dict, ctx: SkillContext) -> dict:
    """市场中性回放：portfolio_compare（评估型，不消耗试验预算）。"""
    from alphaforge.core.backtest.portfolio import portfolio_compare

    panel = _need(ctx, "panel")
    if panel is None or not inputs.get("factor_col"):
        return {"status": "skipped", "reason": "缺 panel / factor_col（由会话循环注入）"}
    return portfolio_compare(
        panel,
        factor_col=str(inputs["factor_col"]),
        buy_time=str(inputs.get("buy_time", "")),
        sell_time=str(inputs.get("sell_time", "")),
        top_quantile=float(inputs.get("top_quantile", 0.10)),
        direction=int(inputs.get("direction", 1)),
    )


def _run_capacity_analysis(inputs: dict, ctx: SkillContext) -> dict:
    """容量分析：capacity_curve。所需 weights / daily / liquidity 经 ctx.extra 注入。"""
    from alphaforge.core.backtest.capacity import capacity_curve

    weights = _need(ctx, "weights")
    daily = _need(ctx, "daily")
    liquidity = _need(ctx, "liquidity")
    if weights is None or daily is None or liquidity is None or ctx.cfg is None:
        return {"status": "skipped", "reason": "缺 weights / daily / liquidity / cfg（由会话循环注入）"}
    cap = ctx.cfg.capacity
    return capacity_curve(
        weights, daily, liquidity, ctx.cfg.cost.to_model(),
        segment=str(ctx.extra.get("segment", "research")),
        impact_coefs=list(ctx.extra.get("impact_coefs", [cap.impact_coef])),
        aum_grid=list(ctx.extra.get("aum_grid", cap.aum_grid)),
        max_participation=float(inputs.get("max_participation", cap.max_participation)),
        can_cross=bool(inputs.get("can_cross", True)),
    )


def _run_attribution(inputs: dict, ctx: SkillContext) -> dict:
    """alpha/beta 归因：alpha_beta_decompose（评估型）。"""
    from alphaforge.core.backtest.attribution import alpha_beta_decompose

    port_daily_net = _need(ctx, "port_daily_net")
    bench_ret = _need(ctx, "bench_ret")
    if port_daily_net is None or bench_ret is None:
        return {"status": "skipped", "reason": "缺 port_daily_net / bench_ret（由会话循环注入）"}
    return alpha_beta_decompose(
        port_daily_net, bench_ret,
        segment=str(inputs.get("segment", "research")),
        min_days=int(inputs.get("min_days", 30)),
    )


def _run_significance_test(inputs: dict, ctx: SkillContext) -> dict:
    """单因子显著性：factor_significance（评估型）。"""
    from alphaforge.core.backtest.significance import factor_significance

    merged = _need(ctx, "merged")
    if merged is None or not inputs.get("factor_col"):
        return {"status": "skipped", "reason": "缺 merged / factor_col（由会话循环注入）"}
    return factor_significance(
        merged,
        factor_col=str(inputs["factor_col"]),
        ret_col=str(inputs.get("ret_col", "fwd_ret")),
        buy_time=str(inputs.get("buy_time", "")),
        sell_time=str(inputs.get("sell_time", "")),
    )


def _run_dossier_report(inputs: dict, ctx: SkillContext) -> dict:
    """尽调报告：build_dossier（纯只读聚合，不碰 holdout）。产物经 ctx.extra 注入。"""
    from alphaforge.core.report.dossier_report import build_dossier

    e = ctx.extra
    return build_dossier(
        run_id=ctx.run_id,
        manifest=e.get("manifest", {}),
        data_quality=e.get("data_quality", {}),
        governance=e.get("governance", {}),
        significance=e.get("significance", {}),
        alpha_beta=e.get("alpha_beta", {}),
        scorecard=e.get("scorecard", {}),
        candidate_comparison=e.get("candidate_comparison", {}),
        factor_combo=e.get("factor_combo", {}),
        discovery=e.get("discovery", {}),
    )


def _run_data_freshness(inputs: dict, ctx: SkillContext) -> dict:
    """数据新鲜度探针：build_data_freshness（纯函数，只消费 meta）。"""
    from alphaforge.kernel.io.freshness import build_data_freshness

    panel_meta = _need(ctx, "panel_meta")
    if panel_meta is None:
        return {"status": "skipped", "reason": "缺 panel_meta（由会话循环注入）"}
    return build_data_freshness(panel_meta, news_coverage=ctx.extra.get("news_coverage"))


def _run_sentiment_context(inputs: dict, ctx: SkillContext) -> dict:
    """舆情上下文：digest + fear&greed (+可选 attach)。函数内局部 import providers。"""
    from alphaforge.providers.sentiment import (
        attach_sentiment,
        build_news_digest,
        fear_greed_index,
    )

    news_items = _need(ctx, "news_items")
    panel = _need(ctx, "panel")
    if news_items is None or panel is None:
        return {"status": "skipped", "reason": "缺 news_items / panel（由会话循环注入）"}

    fg = fear_greed_index(panel, benchmark_symbol=str(inputs.get("benchmark_symbol", "SPY")),
                          news_items=news_items)
    start = str(ctx.extra.get("start", ""))
    end = str(ctx.extra.get("end", ""))
    digest = build_news_digest(news_items, start, end, fear_greed=fg,
                               max_headlines=int(inputs.get("max_headlines", 12)))
    out = {"news_digest": digest, "fear_greed": fg}
    if bool(inputs.get("attach", False)):
        out["sentiment_panel_rows"] = int(len(attach_sentiment(panel, news_items, ctx.cfg)))
    return out


def _run_data_onboarding(inputs: dict, ctx: SkillContext) -> dict:
    """统一数据接入：build_panel + quality_report。函数内局部 import providers。"""
    from alphaforge.providers.data.panel import build_panel
    from alphaforge.providers.data.quality import quality_report

    if ctx.cfg is None or not inputs.get("start") or not inputs.get("end"):
        return {"status": "skipped", "reason": "缺 cfg / start / end（由会话循环注入）"}
    panel, meta = build_panel(
        ctx.cfg, str(inputs["start"]), str(inputs["end"]),
        symbols=inputs.get("symbols"),
        use_cache=bool(inputs.get("use_cache", True)),
        source=ctx.extra.get("source"),
    )
    quality = quality_report(panel, meta)
    return {"panel_meta": meta, "quality_report": quality, "n_rows": int(len(panel))}


# 技能名 → run 闭包。
_RUNS = {
    "factor_discovery": _run_factor_discovery,
    "group_search": _run_group_search,
    "mcts_search": _run_mcts_search,
    "intraday_react": _run_intraday_react,
    "market_neutral_replay": _run_market_neutral_replay,
    "capacity_analysis": _run_capacity_analysis,
    "attribution": _run_attribution,
    "significance_test": _run_significance_test,
    "dossier_report": _run_dossier_report,
    "data_freshness": _run_data_freshness,
    "sentiment_context": _run_sentiment_context,
    "data_onboarding": _run_data_onboarding,
}


def load_first_party(registry: SkillRegistry, validate: bool = True) -> SkillRegistry:
    """发现并注册首批一方技能（描述符 + run 闭包），随后校验 Skill DAG。

    Args:
        registry: 目标 ``SkillRegistry``。
        validate: 注册后是否立即校验 DAG（无环 + 权限单调不增）。

    Returns:
        同一 registry（已填充）。

    Raises:
        SkillValidationError: 描述符解析失败、DAG 有环、或权限沿调用边上升。
    """
    names = registry.discover(_FIRST_PARTY_DIR)

    # 为已注册描述符绑定 run 闭包。
    bound = 0
    for name in names:
        run = _RUNS.get(name)
        if run is not None:
            registry._runs[name] = run   # 绑定执行闭包（描述符已由 discover 注册）
            bound += 1

    emit("info", "首批一方技能已加载", method="load_first_party",
         detail=f"注册 {len(names)} 个，绑定 run {bound} 个：{sorted(names)}", level="good")

    if validate:
        registry.validate_dag()
    return registry


__all__ = ["load_first_party"]
