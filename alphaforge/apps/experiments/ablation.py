"""Ablation test 框架：逐一关闭/替换组件，量化其对 IC 与组合收益的贡献。

可消融维度：横截面标准化、风险(波动)归一、卖点封板顺延、风格中性化、股票池规模。
每个维度给 baseline vs ablated 的 rank_ic 与 top10% 平均收益及差值。
"""

from __future__ import annotations

import pandas as pd

from alphaforge.config import AppConfig
from alphaforge.core.backtest.combos import run_36_combo
from alphaforge.core.factors import library as L
from alphaforge.core.factors.normalize import neutralize, standardize_cross_section
from alphaforge.core.factors.registry import FactorRegistry
from alphaforge.core.utils import safe_div
from alphaforge.kernel.runtime.combine import evaluate_factor_ic
from alphaforge.market import get_market


def _settlement(panel: pd.DataFrame, cfg: AppConfig, rep_buy: str, rep_sell: str):
    """据市场规格派生 T+0 结算锚点；面板为空时回落次日口径 (None, None)。"""
    if panel is None or not len(panel):
        return None, None
    spec = get_market(cfg.market.market_id)
    plan = spec.calendar.settlement_anchor(sorted(panel["trade_date"].unique().tolist()), rep_buy, rep_sell)
    return plan.sell_date_map, plan.sell_minute


def _ic_and_ret(panel: pd.DataFrame, col: str, cfg: AppConfig, direction: int, buy_time: str, sell_time: str,
                sell_postpone: bool, sell_date_map: dict | None, sell_minute: str | None) -> dict:
    ic = evaluate_factor_ic(panel, col, buy_time, sell_time, sell_date_map=sell_date_map, sell_minute=sell_minute)
    bt = run_36_combo(panel, col, [buy_time], [sell_time], [0.10], direction=direction, sell_postpone=sell_postpone,
                      sell_date_map=sell_date_map, sell_minute=sell_minute)
    ret = bt["combo_summary"][0]["mean_return"] if bt["combo_summary"] else None
    return {"rank_ic": ic["rank_ic"], "top10_mean_return": ret}


def run_ablation(panel: pd.DataFrame, registry: FactorRegistry, cfg: AppConfig, factor_id: str = "rev_20b",
                 buy_time: str = "10:00", sell_time: str = "14:45") -> dict:
    if panel is None or not len(panel):
        return {"experiment": "ablation", "factor_id": factor_id, "note": "空面板，无法消融。", "ablations": []}
    panel = panel.copy()
    direction = registry.spec(factor_id).default_direction
    raw_col, z_col = factor_id, factor_id + "_z"
    if z_col not in panel.columns:
        panel[z_col] = standardize_cross_section(panel, raw_col)

    spec = get_market(cfg.market.market_id)
    sell_postpone = bool(spec.supports_sell_postpone)   # 美股 T+0 = False（按 spec，而非配置默认）
    sdm, smin = _settlement(panel, cfg, buy_time, sell_time)

    baseline = _ic_and_ret(panel, z_col, cfg, direction, buy_time, sell_time, sell_postpone, sdm, smin)
    ablations = []

    # A) 关闭横截面标准化（用原始因子）
    ablations.append({"ablation": "no_standardize", "desc": "用原始因子替代横截面稳健标准化",
                      **_delta(baseline, _ic_and_ret(panel, raw_col, cfg, direction, buy_time, sell_time, sell_postpone, sdm, smin))})

    # B) 关闭卖点封板顺延（美股本就无顺延，此维度作回归对照）
    ablations.append({"ablation": "no_sell_postpone", "desc": "卖点封板直接剔除而非顺延",
                      **_delta(baseline, _ic_and_ret(panel, z_col, cfg, direction, buy_time, sell_time, False, sdm, smin))})

    # C) 风险归一（除以同窗波动）—— 针对反转/动量类
    w = registry.spec(factor_id).lookback or 20
    try:
        panel["_abl_volscale"] = standardize_cross_section(
            panel.assign(_v=safe_div(pd.to_numeric(panel[raw_col], errors="coerce"), L.roll(panel, L.log_return(panel), w, "std"))), "_v")
        ablations.append({"ablation": "add_vol_scaling", "desc": "因子除以同窗波动后再标准化",
                          **_delta(baseline, _ic_and_ret(panel, "_abl_volscale", cfg, direction, buy_time, sell_time, sell_postpone, sdm, smin))})
    except Exception as e:  # noqa: BLE001
        ablations.append({"ablation": "add_vol_scaling", "desc": "失败", "error": str(e)})

    # D) 风格中性化（对流动性 rank + 波动中性）
    try:
        for s in ("amount_xs_rank", "volatility_20b"):
            if s not in panel.columns:
                _, f = registry.get(s)
                panel[s] = pd.to_numeric(f(panel), errors="coerce")
        panel["_abl_neut"] = neutralize(panel.assign(_v=panel[z_col]).rename(columns={"_v": "_neutbase"}),
                                        "_neutbase", ["amount_xs_rank", "volatility_20b"])
        ablations.append({"ablation": "neutralize_style", "desc": "对流动性/波动代理横截面中性化",
                          **_delta(baseline, _ic_and_ret(panel, "_abl_neut", cfg, direction, buy_time, sell_time, sell_postpone, sdm, smin))})
    except Exception as e:  # noqa: BLE001
        ablations.append({"ablation": "neutralize_style", "desc": "失败", "error": str(e)})

    # E) 股票池减半（取流动性前 50%）
    try:
        amt = panel.groupby("symbol")["amount"].mean()
        keep = amt.sort_values(ascending=False).head(max(5, len(amt) // 2)).index
        sub = panel[panel["symbol"].isin(keep)]
        ablations.append({"ablation": "universe_half", "desc": "股票池缩到流动性前 50%",
                          **_delta(baseline, _ic_and_ret(sub, z_col, cfg, direction, buy_time, sell_time, sell_postpone, sdm, smin))})
    except Exception as e:  # noqa: BLE001
        ablations.append({"ablation": "universe_half", "desc": "失败", "error": str(e)})

    return {"experiment": "ablation", "factor_id": factor_id, "eval_combo": {"buy_time": buy_time, "sell_time": sell_time},
            "settlement": {"mode": "T+0" if sdm is not None else "next_day", "sell_minute": smin, "sell_postpone": sell_postpone},
            "baseline": baseline, "ablations": ablations}


def _delta(base: dict, abl: dict) -> dict:
    return {
        "rank_ic": abl["rank_ic"], "top10_mean_return": abl["top10_mean_return"],
        "delta_rank_ic": None if (base["rank_ic"] is None or abl["rank_ic"] is None) else round(abl["rank_ic"] - base["rank_ic"], 6),
        "delta_return": None if (base["top10_mean_return"] is None or abl["top10_mean_return"] is None) else round(abl["top10_mean_return"] - base["top10_mean_return"], 6),
    }
