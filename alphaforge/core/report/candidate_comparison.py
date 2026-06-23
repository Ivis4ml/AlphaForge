"""候选对比与决策层（Round 7）：把 R4-R6 尽调透镜应用到所有候选（gated 单因子 + GRPO 组合），
用【透明可追溯字典序】排序，回应"高 IC ≠ 可投资"。纯组装：只读既有产物、不重算标准化、不调 counter、不碰 holdout。

诚实边界（设计评审一致裁决）：
- 单因子(FDR-NW gated，已多重校正) 与 组合(NW/FM 单独显著，未跨候选 FDR 校正，DATA_GAP) 永不混排，分两层各自排序；
- 组合 gated_fdr_nw=None（不伪造 True）；net_sharpe 是 GRPO 被优化量，仅作层内平手末键并标偏差；
- sealed_ic 仅"封闭段一次性核对"灰显分区、绝不参与排序/评分卡；
- 排序无加权综合分、无单一名次评级；规则字符串随产物输出，可被用户复算。

核心隔离（迁移自 A 股 ``mfa.report.candidate_comparison``）：候选尽调的重算引擎（``candidate_dossier``、
组合合成 ``compose``）属 kernel / 搜索运行时、非市场无关纯计算核心，故不在 ``core`` 内 import；改由调用方
注入这两个可调用对象（``candidate_dossier_fn`` / ``compose_fn``）。本模块仍保有候选卡组装、字典序排序、
口径头与免责声明等全部纯聚合契约。前向收益帧 ``_forward_ret_frame`` 与名层前向 ``name_level_fwd`` 在 core
内有实现，按需惰性引用。
"""

from __future__ import annotations

from typing import Callable

import pandas as pd

from alphaforge.core.report.scorecard import build_scorecard

_MAX_SINGLE = 3
_MAX_COMBO = 5


def _core_green_count(dims: list[dict]) -> int:
    return sum(1 for d in dims if d.get("pit_safe") and not d.get("is_assumption") and d.get("color") == "green")


def _same_sign_consistency(mini_ab: dict) -> float | None:
    parts = []
    sub = mini_ab.get("subinterval_stability") or {}
    if sub.get("available") and sub.get("sign_consistency") is not None:
        parts.append(float(sub["sign_consistency"]))
    bb = (mini_ab.get("sampling_robustness") or {}).get("block_bootstrap") or {}
    if bb.get("available") and bb.get("same_sign_ratio") is not None:
        parts.append(float(bb["same_sign_ratio"]))
    return round(sum(parts) / len(parts), 3) if parts else None


def _rank_layer(cands: list[dict]) -> list[dict]:
    """层内字典序降序：核心维绿灯数 → 研究段同号一致性 → net Sharpe（搜索奖励维，仅平手末键）。"""
    def key(c):
        return (c.get("core_green_count", 0),
                c.get("same_sign_consistency") if c.get("same_sign_consistency") is not None else -1.0,
                c.get("net_sharpe") if c.get("net_sharpe") is not None else -1e9)
    ranked = sorted(cands, key=key, reverse=True)
    for i, c in enumerate(ranked):
        c["rank"] = i + 1
        c["sort_key"] = {"core_green_count": c.get("core_green_count", 0),
                         "same_sign_consistency": c.get("same_sign_consistency"),
                         "net_sharpe": c.get("net_sharpe"), "net_sharpe_note": "搜索奖励维、非独立证据、仅平手决胜"}
    return ranked


def _candidate_card(label: str, kind: str, mini: dict, sc: dict, extra: dict) -> dict:
    return {
        "label": label, "kind": kind,
        "overall_color": sc["overall_color"], "dimensions": sc["dimensions"],
        "core_green_count": _core_green_count(sc["dimensions"]),
        "same_sign_consistency": _same_sign_consistency(mini),
        "net_sharpe": mini.get("net_sharpe"), "net_beta": mini.get("net_beta"),
        "dir_norm_ic": mini.get("dir_norm_ic"), "mean_turnover": mini.get("mean_turnover"),
        **extra,
    }


def build_candidate_comparison(research_fm: pd.DataFrame, registry, cfg, gated: list[str],
                               pareto_front: list[dict], windows, bench: pd.Series,
                               rep_buy: str, rep_sell: str, roundtrip_bps: float,
                               candidate_dossier_fn: Callable, compose_fn: Callable) -> dict:
    """组装候选对比产物（research_fm 须已切段、含 _sty_beta；调用方保证不碰 holdout）。

    重算引擎由调用方注入（保 core 与 kernel/搜索运行时解耦）：
    - ``candidate_dossier_fn(research_fm, col, rep_buy, rep_sell, cfg, windows, bench, direction=, fwd_all=, fwd_nl=)``
      产出与 ``alpha_beta`` 同形状的 mini 字典（A 股原 ``mfa.backtest.dossier.candidate_dossier``）。
    - ``compose_fn(work, cols, signs, op, coeffs)`` 把多 ``_z`` 列按方向/系数/算子合成单一 Series
      （A 股原 ``mfa.agent.group_search._compose``）。
    """
    from alphaforge.core.backtest.portfolio import name_level_fwd
    from alphaforge.core.governance.sealed import _forward_ret_frame

    # 卖点封板顺延口径：AlphaForge 把 A 股 LimitConfig 泛化为 TradabilityConfig（cfg.tradability），
    # 不再有 cfg.limit；美股 T+0 默认 sell_postpone=False。兼容旧 cfg.limit 命名（getattr 回退）。
    _sell_postpone = bool(getattr(getattr(cfg, "tradability", None), "sell_postpone",
                                  getattr(getattr(cfg, "limit", None), "sell_postpone", False)))

    # 循环外预计算候选无关前向帧（性能：避免 N 次重算）
    fwd_all = _forward_ret_frame(research_fm, rep_buy, rep_sell)
    fwd_nl = name_level_fwd(research_fm, rep_buy, rep_sell, sell_postpone=_sell_postpone)

    # —— 第一层：过 FDR-NW 硬门控的单因子（已多重校正）——
    single_layer: list[dict] = []
    for fid in (gated or [])[:_MAX_SINGLE]:
        col = fid + "_z"
        if col not in research_fm.columns:
            continue
        direction = registry.spec(fid).default_direction if fid in registry.ids() else 1
        mini = candidate_dossier_fn(research_fm, col, rep_buy, rep_sell, cfg, windows, bench,
                                    direction=direction, fwd_all=fwd_all, fwd_nl=fwd_nl)
        sc = build_scorecard({}, {"gated_top_factors": gated}, mini, fid, roundtrip_bps)
        single_layer.append(_candidate_card(
            fid, "single", mini, sc,
            {"gate_kind": "fdr_nw_single", "gated_fdr_nw": sc["gated_fdr_nw"]}))

    # —— 第二层：探索性 GRPO 组合（NW/FM 单独显著，未跨候选 FDR 校正）——
    combo_layer: list[dict] = []
    sealed_review: list[dict] = []
    work = research_fm
    for c in (pareto_front or [])[:_MAX_COMBO]:
        facs = c.get("factors") or []
        usable = [f for f in facs if f in registry.ids() and (registry.spec(f).factor_id + "_z") in work.columns]
        if not usable:
            continue
        cols = [registry.spec(f).factor_id + "_z" for f in usable]
        signs = {registry.spec(f).factor_id + "_z": int((c.get("signs") or {}).get(f, registry.spec(f).default_direction)) for f in usable}
        coeffs = {registry.spec(f).factor_id + "_z": float((c.get("coeffs") or {}).get(f, 1.0)) for f in usable}
        op = c.get("op", "linear")
        work["__cand"] = compose_fn(work, cols, signs, op, coeffs)   # 仅在 research 副本上物化（同 research 合成口径）
        label = "+".join(usable) + (f"·{op}" if op != "linear" else "")
        mini = candidate_dossier_fn(work, "__cand", rep_buy, rep_sell, cfg, windows, bench,
                                    direction=1, fwd_all=fwd_all, fwd_nl=fwd_nl)   # 组合已方向归一 → direction=1
        sc = build_scorecard({}, {}, mini, label, roundtrip_bps)                  # gov 空 → gated_fdr_nw=False
        combo_layer.append(_candidate_card(
            label, "combo", mini, sc,
            {"gate_kind": "nw_fm_combo", "gated_fdr_nw": None, "combo_sig_level": c.get("sig_level"),
             "combo_caveat": "GRPO 多目标搜索是过拟合通道、Pareto 前沿系搜出、net_sharpe 是被优化量；"
                             "NW/FM 单独显著未跨候选 FDR 校正（DATA_GAP），不与单因子 gated 等价。"}))
        if c.get("sealed_ic") is not None:
            sealed_review.append({"label": label, "sealed_ic": c.get("sealed_ic")})

    single_ranked = _rank_layer(single_layer)
    combo_ranked = _rank_layer(combo_layer)
    return {
        "caliber": {"buy_time": rep_buy, "sell_time": rep_sell, "top_quantile": 0.10, "scheme": "rank",
                    "roundtrip_bps": roundtrip_bps, "sell_postpone": _sell_postpone,
                    "note": "所有候选用同一口径在 research 段重算（不沿用候选自带 scheme / 不读 objectives.net_sharpe）。"},
        "single_layer": single_ranked, "combo_layer": combo_ranked,
        "sealed_review": sealed_review,
        "truncated": {"gated_total": len(gated or []), "gated_shown": len(single_ranked),
                      "pareto_total": len(pareto_front or []), "combo_shown": len(combo_ranked)},
        "ranking_rule": ("层内字典序降序：核心维(PIT 安全非假设)绿灯数 → 研究段同号一致性(子区间+分块自助) → "
                         "net Sharpe(搜索奖励维、非独立证据、仅平手决胜)。两层永不混排；无加权综合分、无单一名次评级。"),
        "disclaimer": ("已过尽调候选的多维诊断对照与可追溯排序；单因子=FDR-NW 过门控(已多重校正)，"
                       "组合=NW/FM 单独显著(未跨候选 FDR 校正，DATA_GAP)、gated_fdr_nw=None；"
                       "sealed_ic 仅封闭段一次性核对、不参与排序；capacity/PCA/decay/regime/crowding 对候选不评估(DATA_GAP，评分卡判灰)；"
                       "历史描述性诊断，非预测、非投资建议。"),
    }
