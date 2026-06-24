"""实验二 · 卖出条件优化（动态退出 vs 固定时点）。

用 ExitScore 动态卖出（止盈/止损/时间止）替代固定时点卖出，比较各因子 top10/5/1% 收益。
参数事先固定，不据结果调参。
"""

from __future__ import annotations

import pandas as pd

from alphaforge.config import AppConfig
from alphaforge.core.backtest.combos import run_36_combo
from alphaforge.core.backtest.exits import ExitParams, run_dynamic_exit
from alphaforge.core.factors.registry import FactorRegistry
from alphaforge.market import get_market


def _settlement(panel: pd.DataFrame, cfg: AppConfig, rep_buy: str, rep_sell: str):
    """据市场规格派生 T+0 结算锚点；面板为空时回落次日口径 (None, None)。"""
    if panel is None or not len(panel):
        return None, None
    spec = get_market(cfg.market.market_id)
    plan = spec.calendar.settlement_anchor(sorted(panel["trade_date"].unique().tolist()), rep_buy, rep_sell)
    return plan.sell_date_map, plan.sell_minute


def run_exp2(panel: pd.DataFrame, registry: FactorRegistry, cfg: AppConfig,
             factor_ids: list[str] | None = None, buy_time: str = "10:00", sell_time_baseline: str = "14:45",
             combos: list[dict] | None = None, combo_src: str = "GRPO") -> dict:
    if panel is None or not len(panel):
        return {"experiment": "exp2_dynamic_exit", "note": "空面板，无法回测。", "comparison": []}
    panel = panel.copy()
    factor_ids = factor_ids or registry.ids()[:6]
    params = ExitParams()
    spec = get_market(cfg.market.market_id)
    sell_postpone = bool(spec.supports_sell_postpone)   # 美股 T+0 = False（按 spec，而非配置默认）
    sell_date_map, sell_minute = _settlement(panel, cfg, buy_time, sell_time_baseline)
    rows = []
    for fid in factor_ids:
        col = fid + "_z" if (fid + "_z") in panel.columns else fid
        if col not in panel.columns:
            continue
        direction = registry.spec(fid).default_direction
        # 固定时点基线（单一买点 × 同基线卖点；美股 T+0 当日结算）
        base = run_36_combo(panel, col, [buy_time], [sell_time_baseline], cfg.backtest.top_quantiles,
                            direction=direction, sell_postpone=sell_postpone,
                            sell_date_map=sell_date_map, sell_minute=sell_minute)
        base_by_q = {r["top_quantile"]: r["mean_return"] for r in base["combo_summary"]}
        # 动态退出（结算锚点经 sell_date_map 注入；run_dynamic_exit 内部解析卖点分钟）
        dyn = run_dynamic_exit(panel, col, [buy_time], cfg.backtest.top_quantiles, direction, params,
                               sell_date_map=sell_date_map)
        dyn_by_q = {r["top_quantile"]: r for r in dyn}
        for q in cfg.backtest.top_quantiles:
            d = dyn_by_q.get(q, {})
            rows.append({
                "factor_id": fid, "kind": "single", "top_quantile": q,
                "fixed_mean_return": base_by_q.get(q),
                "dynamic_mean_return": d.get("mean_return"),
                "dynamic_sharpe": d.get("sharpe"),
                "rule_mix": d.get("rule_mix"),
                "delta": None if (base_by_q.get(q) is None or d.get("mean_return") is None)
                else round(d["mean_return"] - base_by_q[q], 6),
            })

    # GRPO/MCTS 找到的 Pareto 前沿组合：物化组合列后同样做 固定 vs 动态卖出 对照（A/B 也要含组合，不只单因子）
    from alphaforge.kernel.search.group_search import _compose
    for c in (combos or []):
        facs = c.get("factors") or []
        cols = [f + "_z" for f in facs if (f + "_z") in panel.columns]
        if len(cols) < 2:
            continue
        signs = {f + "_z": (c.get("signs") or {}).get(f, registry.spec(f).default_direction)
                 for f in facs if (f + "_z") in panel.columns}
        # coeffs 必须以 _z 列名为键（_compose 按列名查权重）；前沿里 coeffs 以原始因子名存储，需重建，
        # 否则按原始名键查永远 miss、退化为等权，与前沿表/封闭段打分口径不一致。
        coeffs = {f + "_z": float((c.get("coeffs") or {}).get(f, 1.0))
                  for f in facs if (f + "_z") in panel.columns}
        ccol = "__exp2_combo"
        try:
            panel[ccol] = _compose(panel, cols, signs, c.get("op", "linear"), coeffs)
            base = run_36_combo(panel, ccol, [buy_time], [sell_time_baseline], cfg.backtest.top_quantiles,
                                direction=1, sell_postpone=sell_postpone,
                                sell_date_map=sell_date_map, sell_minute=sell_minute)
            base_by_q = {r["top_quantile"]: r["mean_return"] for r in base["combo_summary"]}
            dyn = run_dynamic_exit(panel, ccol, [buy_time], cfg.backtest.top_quantiles, 1, params,
                                   sell_date_map=sell_date_map)
            dyn_by_q = {r["top_quantile"]: r for r in dyn}
        except Exception:  # noqa: BLE001
            continue
        fid = "+".join(facs)
        src = c.get("__src", combo_src)   # 每个组合按自身来源标注（both 模式 GRPO/MCTS 混合）
        for q in cfg.backtest.top_quantiles:
            d = dyn_by_q.get(q, {})
            rows.append({
                "factor_id": fid, "kind": "combo", "src": src, "op": c.get("op", "linear"),
                "top_quantile": q,
                "fixed_mean_return": base_by_q.get(q),
                "dynamic_mean_return": d.get("mean_return"),
                "dynamic_sharpe": d.get("sharpe"),
                "rule_mix": d.get("rule_mix"),
                "delta": None if (base_by_q.get(q) is None or d.get("mean_return") is None)
                else round(d["mean_return"] - base_by_q[q], 6),
            })
    if "__exp2_combo" in panel.columns:
        panel.drop(columns="__exp2_combo", inplace=True)
    return {
        "experiment": "exp2_dynamic_exit",
        "exit_params": {"take_profit": params.take_profit, "stop_loss": params.stop_loss,
                        "max_hold_time": params.max_hold_time, "label": params.label},
        "buy_time": buy_time, "baseline_sell_time": sell_time_baseline,
        "settlement": {"mode": "T+0" if sell_date_map is not None else "next_day",
                       "sell_minute": sell_minute, "sell_postpone": sell_postpone},
        "comparison": rows,
    }
