"""统一研究工具层（B-1，打通底层 / 保留两入口）。

问题：流水线（cross-section 全链路）、研究 Agent（单票日内 ReAct）、Agent Swarm（并行）三套
入口此前各自 import combine / sealed / normalize / portfolio / significance，评估口径（标准化、
RankIC、净收益、成本、封闭协议、对抗 critic）有重复甚至漂移的风险。

本模块把这些规范化为【唯一的研究内核 + 共享动作空间】：所有入口都调用这里的同一套函数，
从而口径强制一致；同时三个 UI 入口（研究 Agent / Swarm / 流水线）保留不变。`TOOL_REGISTRY`
列出共享工具及其使用方，`caliber()` 给出统一口径快照（成本/中性化/标准化/IC方法/封闭协议）。

横截面 RankIC 与单票日内 IC 是两类不同对象：前者跨股（流水线/Swarm/发现共享本内核），
后者沿 bar（研究 Agent 用 intraday 原语）。两者共享成本模型、对抗 critic、双轨 LLM、治理与封闭协议。
"""

from __future__ import annotations

import pandas as pd

from alphaforge.core.backtest.cost import DEFAULT_COST, CostModel
from alphaforge.core.factors.normalize import robust_z, standardize_cross_section, winsorize_mad
from alphaforge.kernel.runtime import combine

# ---- 规范化的横截面内核（唯一实现，供各入口复用）----


def standardize_series(raw: pd.Series, panel: pd.DataFrame) -> pd.Series:
    """对候选 Series 做横截面去极值+稳健标准化（只读 panel 分组键，不加列）。

    与 normalize.standardize_cross_section 同口径（robust_z∘winsorize_mad，按 trade_date+minute 分组），
    但作用于内存中的 raw 序列，供 Swarm 工人线程安全调用。
    """
    return raw.groupby([panel["trade_date"], panel["minute"]], sort=False).transform(
        lambda s: robust_z(winsorize_mad(s)))


def standardize_column(panel: pd.DataFrame, factor_col: str, gkey: pd.Series | None = None) -> pd.Series:
    """对面板中已有列做横截面标准化（流水线/发现用）。gkey：可选预计算整数截面键，复用提速。"""
    return standardize_cross_section(panel, factor_col, gkey=gkey)


def window_ic(panel: pd.DataFrame, col: str, window: tuple[str, str], buy: str, sell: str,
              sell_date_map: dict[str, str] | None = None, sell_minute: str | None = None) -> float | None:
    """某时间窗内、面板已有列的横截面 RankIC（规范化口径）。

    ``sell_date_map`` / ``sell_minute`` 为可选结算锚点覆盖（默认 None 时回落到封闭协议的次日同点口径，
    保持 A 股 T+1 不变；非 A 股市场可显式传入泛化结算映射）。
    """
    from alphaforge.core.governance.sealed import window_ic as _wic
    return _wic(panel, col, window, buy, sell, sell_date_map=sell_date_map, sell_minute=sell_minute)


def window_ic_series(panel: pd.DataFrame, z: pd.Series, window: tuple[str, str], buy: str, sell: str) -> float | None:
    """某时间窗内、内存标准化序列的横截面 RankIC（只读，不加列）。与 window_ic 同口径。"""
    from alphaforge.core.backtest.metrics import ic_series, ic_summary

    lo, hi = window
    mask = (panel["trade_date"] >= lo) & (panel["trade_date"] <= hi)
    sub = panel[mask]
    if sub.empty:
        return None
    fwd = combine._forward_ret_frame(sub, buy, sell)
    tmp = sub[["trade_date", "symbol", "minute"]].copy()
    tmp["_f"] = z[mask].to_numpy()
    fbuy = tmp[tmp["minute"].eq(buy)][["trade_date", "symbol", "_f"]].drop_duplicates(["trade_date", "symbol"])
    df = fbuy.merge(fwd, on=["trade_date", "symbol"], how="inner")
    df = df[df["buy_ok"].fillna(False)].rename(columns={"_f": "f", "fwd_ret": "r"})   # 与 evaluate_factor_ic 同口径
    if df.empty:
        return None
    return ic_summary(ic_series(df, "f", "r"))["rank_ic"]


def evaluate_factor(panel: pd.DataFrame, col: str, buy: str, sell: str,
                    cost: CostModel | None = None,
                    sell_date_map: dict[str, str] | None = None, sell_minute: str | None = None) -> dict:
    """规范化单因子快评：RankIC + 多 horizon 衰减 + 净收益（rank 加权 top10% 组合）。

    这是研究 Agent / Swarm 快速打分用的统一入口；流水线 36 组合是其穷举版本，同口径。
    ``sell_date_map`` / ``sell_minute`` 为可选结算锚点覆盖（默认 None 时沿用封闭协议次日同点口径）。
    """
    from alphaforge.core.backtest.portfolio import build_portfolio

    cost = cost or DEFAULT_COST
    ic = combine.evaluate_factor_ic(panel, col, buy, sell, sell_date_map=sell_date_map, sell_minute=sell_minute)
    horizon = combine.multi_horizon_ic(panel, col, buy)
    port = build_portfolio(panel, col, buy, sell, top_quantile=0.10, direction=1, scheme="rank", cost=cost)
    summ = port.get("summary") or {}
    return {
        "factor": col, "buy_time": buy, "sell_time": sell,
        "rank_ic": ic.get("rank_ic"), "icir": ic.get("icir"),
        "ic_tstat": ic.get("ic_tstat"), "n_periods": ic.get("n_periods"),
        "net_return_top10": (summ.get("net_realized") or {}).get("mean_return"),
        "mean_turnover": summ.get("mean_turnover"),
        "multi_horizon_ic": horizon,
    }


# ---- 共享服务的薄封装（成本/组合/显著性/样本外/封闭/对抗 critic）----


def portfolio(panel, col, buy, sell, **kw):
    from alphaforge.core.backtest.portfolio import portfolio_compare
    return portfolio_compare(panel, col, buy, sell, **kw)


def significance(merged, factor_col, ret_col, buy, sell):
    from alphaforge.core.backtest.significance import factor_significance
    return factor_significance(merged, factor_col, ret_col, buy, sell)


def walk_forward(panel, col, buy, sell, n_folds: int = 4, embargo: int = 1, fwd_frame=None):
    from alphaforge.core.governance.protocol import walk_forward_ic
    return walk_forward_ic(panel, col, buy, sell, n_folds, embargo, fwd_frame=fwd_frame)


def sealed_split(panel, sealed_lo: str):
    from alphaforge.core.governance.protocol import physical_split
    return physical_split(panel, sealed_lo)


def critique(evidence: dict, **kw):
    from alphaforge.kernel.subagents.critic import critique_factor
    return critique_factor(evidence, **kw)


# ---- 共享动作空间与统一口径快照 ----

TOOL_REGISTRY = [
    {"name": "standardize_cs", "category": "因子", "summary": "横截面去极值+稳健标准化（robust_z∘winsorize_mad，按 trade_date+minute）",
     "used_by": ["流水线", "Swarm", "发现"]},
    {"name": "evaluate_factor", "category": "评估", "summary": "单因子横截面 RankIC + 多 horizon 衰减 + rank 加权净收益",
     "used_by": ["Swarm", "发现", "研究 Agent(横截面验证)"]},
    {"name": "window_ic", "category": "评估", "summary": "指定时间窗的横截面 RankIC（train/val/sealed 通用）",
     "used_by": ["流水线", "Swarm", "发现"]},
    {"name": "portfolio", "category": "回测", "summary": "score→权重（等权/rank/score）+ 换手惩罚，毛/净双口径",
     "used_by": ["流水线", "研究 Agent"]},
    {"name": "significance", "category": "统计", "summary": "Newey-West HAC t 值 + Fama-MacBeth 截面回归",
     "used_by": ["流水线"]},
    {"name": "walk_forward", "category": "样本外", "summary": "purged walk-forward（扩窗 + embargo）样本外 IC",
     "used_by": ["流水线(治理)", "发现"]},
    {"name": "sealed_split", "category": "协议", "summary": "holdout 物理隔离，封闭段仅评估一次",
     "used_by": ["发现", "Swarm"]},
    {"name": "group_search", "category": "组合", "summary": "GRPO×NSGA-II 群体组合搜索：多视角并行 + 多目标 Pareto + 反思 loop（循环内 swarm）",
     "used_by": ["流水线(组合构建)", "研究 Agent(find_factor_combination)"]},
    {"name": "critique", "category": "对抗", "summary": "对抗 critic：成本/样本外/封闭/换手/集中度反驳（机械为准 + LLM 红队附加）",
     "used_by": ["流水线(发现/组合)", "研究 Agent"]},
    {"name": "cost_model", "category": "成本", "summary": "佣金/印花税/滑点 → 往返成本，净收益与敏感性",
     "used_by": ["流水线", "Swarm", "研究 Agent"]},
    {"name": "llm_dual_track", "category": "LLM", "summary": "双轨 LLM：explore 实跑+缓存 / replay 只读缓存（可复现）/ auto",
     "used_by": ["流水线", "Swarm", "研究 Agent", "发现"]},
]


def caliber(cfg=None) -> dict:
    """统一口径快照：各入口共享的评估底座（成本/中性化/标准化/IC方法/封闭/LLM 模式）。"""
    from alphaforge.kernel import llm

    cost = (cfg.cost.to_model() if cfg is not None else DEFAULT_COST)
    return {
        "standardization": "robust_z(winsorize_mad) by trade_date+minute",
        "ic_method": "Spearman RankIC（横截面）；Newey-West HAC t 校正自相关",
        "neutralize": (cfg.neutralize if cfg is not None else True),
        "neutralize_style": "log 成交额/成交量 size/liquidity 代理（缺真实市值/行业 PIT）",
        "cost": cost.as_dict(),
        "sealed_protocol": "时间序三分 train/val/sealed；holdout 物理隔离；封闭段仅开一次",
        "governance": "FDR(NW p) 硬门控；DSR/PBO 诊断；全局 TrialCounter",
        "llm_mode": llm.get_llm_mode(),
        "entries": ["单票日内 ReAct", "全链路流水线", "GRPO 组合搜索", "密封发现", "舆情上下文"],
    }
