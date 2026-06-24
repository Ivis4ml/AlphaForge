"""实验一 · 大模型改进因子（无数据反馈）。

协议：先筛平均 |IC|>0.02 的单因子；对每个用大模型仅凭经济逻辑给 3 个改进变体；
不得用回测反馈迭代，改进后只回测一次；分 2025H1/2025H2/2026H1 三段比较改进幅度。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from alphaforge.config import AppConfig
from alphaforge.core.factors import dsl
from alphaforge.core.factors.normalize import standardize_cross_section
from alphaforge.core.factors.registry import FactorRegistry
from alphaforge.core.utils import get_logger
from alphaforge.kernel.runtime.combine import evaluate_factor_ic
from alphaforge.kernel.subagents import proposer
from alphaforge.market import get_market

log = get_logger("alphaforge.exp1")

# 半年段切分（沿用 mfa.constants.PERIOD_BOUNDS 形状；trade_date 为 'YYYY-MM-DD' 字符串可直接区间比较）。
PERIOD_BOUNDS = {
    "2025H1": ("2025-01-01", "2025-06-30"),
    "2025H2": ("2025-07-01", "2025-12-31"),
    "2026H1": ("2026-01-01", "2026-06-30"),
}


def _settlement(panel: pd.DataFrame, cfg: AppConfig, rep_buy: str, rep_sell: str):
    """据市场规格与代表性买卖时点派生 T+0 结算锚点（美股 same_day_map + 收盘卖点）。

    返回 (sell_date_map, sell_minute)；面板为空时返回 (None, None) 回落次日口径。
    """
    if panel is None or not len(panel):
        return None, None
    spec = get_market(cfg.market.market_id)
    plan = spec.calendar.settlement_anchor(sorted(panel["trade_date"].unique().tolist()), rep_buy, rep_sell)
    return plan.sell_date_map, plan.sell_minute


def _period_ic(panel: pd.DataFrame, col: str, periods: list[str], buy_time: str, sell_time: str,
               sell_date_map: dict | None, sell_minute: str | None) -> dict:
    out = {}
    for p in periods:
        lo, hi = PERIOD_BOUNDS[p]
        sub = panel[(panel["trade_date"] >= lo) & (panel["trade_date"] <= hi)]
        out[p] = evaluate_factor_ic(sub, col, buy_time, sell_time,
                                    sell_date_map=sell_date_map, sell_minute=sell_minute)["rank_ic"] if len(sub) else None
    return out


def run_exp1(panel: pd.DataFrame, registry: FactorRegistry, cfg: AppConfig,
             buy_time: str = "10:00", sell_time: str = "14:45", ic_threshold: float = 0.015,
             top_k: int = 5, max_factors: int = 8) -> dict:
    if panel is None or not len(panel):
        return {"experiment": "exp1_llm_improve", "note": "空面板，无法评估。", "results": []}
    panel = panel.copy()
    periods = [p for p in PERIOD_BOUNDS if any(panel["trade_date"].between(*PERIOD_BOUNDS[p]))] or list(PERIOD_BOUNDS)
    sell_date_map, sell_minute = _settlement(panel, cfg, buy_time, sell_time)

    # 1) 全样本给所有因子打分；优先取 |IC|>阈值者；不足 top_k 则按 |IC| 兜底，保证非空。
    scored = []
    for fid in registry.ids():
        col = fid + "_z" if (fid + "_z") in panel.columns else fid
        if col not in panel.columns:
            continue
        ic = evaluate_factor_ic(panel, col, buy_time, sell_time, sell_date_map=sell_date_map, sell_minute=sell_minute)
        if ic["rank_ic"] is not None:
            scored.append({"factor_id": fid, "col": col, "rank_ic": ic["rank_ic"]})
    scored.sort(key=lambda s: abs(s["rank_ic"]), reverse=True)
    over = [s for s in scored if abs(s["rank_ic"]) > ic_threshold]
    selected = (over if len(over) >= top_k else scored[:top_k])[:max_factors]
    log.info("实验一：|IC|>%.3f 的因子 %d 个；实际改进 %d 个（不足则按 |IC| 取前 %d）",
             ic_threshold, len(over), len(selected), top_k)

    results = []
    for sel in selected:
        spec = registry.spec(sel["factor_id"])
        before = _period_ic(panel, sel["col"], periods, buy_time, sell_time, sell_date_map, sell_minute)
        try:
            variants = proposer.propose(spec, 3, cfg.agent)  # no_feedback：只提议一次
        except Exception as e:  # noqa: BLE001 — 提议器不应拖垮整步
            log.warning("因子 %s 提议失败：%s", sel["factor_id"], e)
            variants = []
        var_out = []
        for v in variants:
            zcol = f"exp1__{v['candidate_id']}"
            try:
                raw = pd.to_numeric(dsl.evaluate(v["dsl_spec"], panel), errors="coerce")
            except Exception as e:  # noqa: BLE001
                var_out.append({**_strip(v), "error": str(e)})
                continue
            finite = raw.replace([np.inf, -np.inf], np.nan).dropna()
            if finite.nunique() < 5:  # 退化变体（近似常量），跳过以免污染结论
                var_out.append({**_strip(v), "error": "退化变体（近似常量），已跳过"})
                continue
            panel[zcol] = standardize_cross_section(panel.assign(_v=raw), "_v")
            after = _period_ic(panel, zcol, periods, buy_time, sell_time, sell_date_map, sell_minute)
            var_out.append({**_strip(v), "after_ic": after, "delta_full": _delta(before, after)})
        results.append({"factor_id": sel["factor_id"], "formula": spec.formula,
                        "before_ic": before, "rank_ic": sel["rank_ic"], "variants": var_out})

    return {
        "experiment": "exp1_llm_improve",
        "protocol": "无数据反馈：仅经济逻辑改进，改进后只回测一次（不足阈值时按 |IC| 取前 K 兜底）",
        "provider": cfg.agent.provider,
        "ic_threshold": ic_threshold,
        "periods": periods,
        "eval_combo": {"buy_time": buy_time, "sell_time": sell_time},
        "settlement": {"mode": "T+0" if sell_date_map is not None else "next_day", "sell_minute": sell_minute},
        "n_over_threshold": len(over),
        "n_selected": len(selected),
        "results": results,
    }


def _strip(v: dict) -> dict:
    return {"candidate_id": v["candidate_id"], "base": v["base"], "formula": v["formula"], "mechanism": v["mechanism"]}


def _delta(before: dict, after: dict) -> dict:
    out = {}
    for p in before:
        b, a = before.get(p), after.get(p)
        out[p] = None if (b is None or a is None) else round(abs(a) - abs(b), 6)
    return out
