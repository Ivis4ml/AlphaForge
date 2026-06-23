"""分钟线因子库（技术规格 §5 八大类，全部按 A/B horizon 分层标注）。

A 类（隔夜可存活，主力 alpha）：量价结构、波动路径、流动性冲击、资金流、稳定性、分布。
B 类（仅 T 日内入场择时，不作持仓 alpha）：短反转、短动量、尾盘动量。

所有因子只用当前及历史分钟信息（trailing rolling），严禁未来函数。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from alphaforge.core.factors.registry import FactorRegistry, FactorSpec
from alphaforge.core.utils import safe_div

# --- 向量化基元（按 symbol 分组，沿 (trade_date, minute_index) 时间序） --------


def _g(df: pd.DataFrame, s: pd.Series):
    """按 (symbol, trade_date) 分组：日内重置，避免跨夜跳空污染日内因子（审查发现修复）。"""
    return s.groupby([df["symbol"], df["trade_date"]], sort=False)


def log_return(df: pd.DataFrame) -> pd.Series:
    # 日内逐 bar 对数收益；每日首 bar = NaN（不含隔夜跳空）
    return np.log1p(_g(df, df["close_adj"]).pct_change())


def ret(df: pd.DataFrame, window: int) -> pd.Series:
    # 日内 window-bar 收益；当日不足 window bar 时以当日首 bar 收盘为基准（不跨夜）
    close = df["close_adj"]
    ref = _g(df, close).shift(window)
    ref = ref.fillna(_g(df, close).transform("first"))
    return close / ref - 1


def _roll_min_periods(window: int) -> int:
    # 上限 6，使长窗因子在 15 分钟（每日 16 bar）下仍可计算；并保证 min_periods <= window
    return min(max(2, window // 3), 6, max(1, window))


def roll(df: pd.DataFrame, s: pd.Series, window: int, op: str) -> pd.Series:
    grouped = s.groupby([df["symbol"], df["trade_date"]], sort=False)
    r = grouped.rolling(window, min_periods=_roll_min_periods(window))
    out = getattr(r, op)()
    return out.reset_index(level=[0, 1], drop=True).reindex(df.index)


def roll_corr(df: pd.DataFrame, a: pd.Series, b: pd.Series, window: int) -> pd.Series:
    """向量化滚动相关：corr = (E[ab]-E[a]E[b]) / (std_a*std_b)。"""
    mp = max(3, window // 3)
    ma = roll(df, a, window, "mean")
    mb = roll(df, b, window, "mean")
    mab = roll(df, a * b, window, "mean")
    va = roll(df, a * a, window, "mean") - ma * ma
    vb = roll(df, b * b, window, "mean") - mb * mb
    cov = mab - ma * mb
    denom = np.sqrt(va.clip(lower=0) * vb.clip(lower=0))
    out = safe_div(cov, denom)
    count = roll(df, a.notna().astype(float), window, "sum")
    return out.where(count >= mp)


def close_position(df: pd.DataFrame) -> pd.Series:
    return safe_div(df["close"] - df["low"], df["high"] - df["low"]).clip(0, 1)


def upper_shadow(df: pd.DataFrame) -> pd.Series:
    return safe_div(df["high"] - df[["open", "close"]].max(axis=1), df["high"] - df["low"]).clip(0, 1)


def lower_shadow(df: pd.DataFrame) -> pd.Series:
    return safe_div(df[["open", "close"]].min(axis=1) - df["low"], df["high"] - df["low"]).clip(0, 1)


# --- 因子库构建 -------------------------------------------------------------


def build_default_registry() -> FactorRegistry:
    reg = FactorRegistry()

    def add(spec: FactorSpec, func):
        reg.register(spec, func)

    # ① 短期反转〔B〕
    for w in (5, 20):
        add(FactorSpec(f"rev_{w}b", "short_reversal", "B_entry_timing", w, ("close_adj",),
                       f"-ret(close_adj,{w})", "短时冲击后均值回归，主要用于入场择时。", -1, "high_turnover"),
            lambda df, w=w: -ret(df, w))
    add(FactorSpec("rev_20b_vol_scaled", "short_reversal", "B_entry_timing", 20, ("close_adj",),
                   "-ret_20 / realized_vol_20", "风险调整反转，降低噪声分钟误触发。", -1, "high_turnover"),
        lambda df: safe_div(-ret(df, 20), roll(df, log_return(df), 20, "std")))

    # ② 短期动量〔B〕
    for w in (5, 20):
        add(FactorSpec(f"mom_{w}b", "short_momentum", "B_entry_timing", w, ("close_adj",),
                       f"ret(close_adj,{w})", "短窗趋势延续，须分状态评估。", 1, "high_turnover"),
            lambda df, w=w: ret(df, w))
    add(FactorSpec("late_mom_8b", "short_momentum", "B_entry_timing", 8, ("close_adj", "session_bucket"),
                   "ret_8 only in closing_reprice", "尾盘重定价段短窗动量，作择时与次日候选标记。", 1, "high_turnover"),
        lambda df: ret(df, 8).where(df["session_bucket"].eq("closing_reprice")))

    # ③ 量价结构〔A〕
    for w in (20, 60):
        add(FactorSpec(f"amount_surge_{w}b", "volume_price_structure", "A_overnight_survivable", w, ("amount",),
                       f"amount/rolling_mean(amount,{w})-1", "成交额相对自身近期水平放大，资金关注度。", 1, "medium_turnover"),
            lambda df, w=w: safe_div(df["amount"], roll(df, df["amount"], w, "mean")) - 1)
    add(FactorSpec("vol_price_corr_20b", "volume_price_structure", "A_overnight_survivable", 20, ("close_adj", "volume"),
                   "corr(ret_1,volchg_1,20)", "量价同步度，捕捉放量上涨/缩量下跌结构。", 1, "medium_turnover"),
        lambda df: roll_corr(df, log_return(df), _g(df, df["volume"]).pct_change(), 20))
    add(FactorSpec("vwap_close_dev_10b", "volume_price_structure", "A_overnight_survivable", 10, ("close_adj", "vwap"),
                   "mean((close_adj-vwap_adj)/close_adj,10)", "收盘相对 VWAP 偏离，近似资金推升位置。", 1, "medium_turnover"),
        lambda df: roll(df, safe_div(df["close_adj"] - df["vwap_adj"], df["close_adj"]), 10, "mean"))

    # ④ 波动与路径形态〔A〕
    for w in (20, 60):
        add(FactorSpec(f"volatility_{w}b", "volatility_path", "A_overnight_survivable", w, ("close_adj",),
                       f"std(log_return,{w})", "实现波动率/路径风险代理，常作风险标签或反向过滤。", -1, "risk_filter"),
            lambda df, w=w: roll(df, log_return(df), w, "std"))
        add(FactorSpec(f"path_eff_{w}b", "volatility_path", "A_overnight_survivable", w, ("close_adj",),
                       f"|ret_{w}|/sum(|ret_1|,{w})", "净收益相对总波动，衡量低噪声单边路径。", 1, "low_turnover"),
            lambda df, w=w: safe_div(ret(df, w).abs(), roll(df, log_return(df).abs(), w, "sum")))
    add(FactorSpec("upper_shadow_20b", "volatility_path", "A_overnight_survivable", 20, ("open", "high", "low", "close"),
                   "mean((high-max(o,c))/(high-low),20)", "长上影压力，作追涨风险过滤。", -1, "risk_filter"),
        lambda df: roll(df, upper_shadow(df), 20, "mean"))
    add(FactorSpec("lower_shadow_20b", "volatility_path", "A_overnight_survivable", 20, ("open", "high", "low", "close"),
                   "mean((min(o,c)-low)/(high-low),20)", "下影承接强度。", 1, "medium_turnover"),
        lambda df: roll(df, lower_shadow(df), 20, "mean"))
    add(FactorSpec("ret_skew_20b", "volatility_path", "A_overnight_survivable", 20, ("close_adj",),
                   "skew(log_return,20)", "分钟收益偏度，右偏常伴随拉升后回落风险。", -1, "medium_turnover"),
        lambda df: roll(df, log_return(df), 20, "skew"))

    # ⑤ 流动性与冲击成本代理〔A，兼风险标签〕
    for w in (20, 60):
        add(FactorSpec(f"illiquidity_{w}b", "liquidity_impact", "A_overnight_survivable", w, ("close_adj", "amount"),
                       f"mean(|ret_1|/(amount+eps),{w})", "Amihud 式冲击成本代理，高值降低可交易性。", -1, "risk_filter"),
            lambda df, w=w: roll(df, safe_div(log_return(df).abs(), df["amount"].abs() + 1.0), w, "mean"))
    add(FactorSpec("amount_xs_rank", "liquidity_impact", "A_overnight_survivable", 1, ("amount",),
                   "cross_section_rank(amount)", "成交额横截面分位排名，流动性代理。", 1, "low_turnover"),
        lambda df: df.groupby(["trade_date", "minute"], sort=False)["amount"].rank(pct=True))

    # ⑥ 资金流与成交驱动〔A〕
    add(FactorSpec("money_flow_proxy_20b", "money_flow", "A_overnight_survivable", 20, ("high", "low", "close", "amount"),
                   "sum((close_pos*2-1)*amount,20)/sum(amount,20)", "无逐笔时以 bar 内位置×成交额近似资金流。", 1, "medium_turnover"),
        lambda df: safe_div(roll(df, (close_position(df) - 0.5) * 2 * df["amount"], 20, "sum"),
                            roll(df, df["amount"], 20, "sum").abs()))
    add(FactorSpec("strong_close_count_20b", "money_flow", "A_overnight_survivable", 20, ("high", "low", "close", "amount"),
                   "count(close_pos>0.8 & amount>ma20,20)", "连续强收盘且带量的持续程度。", 1, "medium_turnover"),
        lambda df: roll(df, (close_position(df).gt(0.8) & df["amount"].gt(roll(df, df["amount"], 20, "mean"))).astype(float), 20, "sum"))

    # ⑦ 稳定性与趋势持续性〔A，多作过滤器〕
    add(FactorSpec("trend_stability_60b", "trend_stability", "A_overnight_survivable", 60, ("close_adj",),
                   "ret_60/sum(|ret_1|,60)", "低噪声趋势持续性，宜作动量过滤器。", 1, "low_turnover"),
        lambda df: safe_div(ret(df, 60), roll(df, log_return(df).abs(), 60, "sum")))

    return reg


def compute_factor_matrix(panel: pd.DataFrame, registry: FactorRegistry | None = None,
                          on_progress=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """在面板上计算所有注册因子，返回 (含因子列的面板, 元信息表)。

    on_progress(i, n, factor_id)：可选回调，每算完一个因子调用一次，供上层流式展示进度。
    """
    reg = registry or build_default_registry()
    out = panel.copy()
    specs = list(reg.specs())
    for i, spec in enumerate(specs):
        _, func = reg.get(spec.factor_id)
        out[spec.factor_id] = pd.to_numeric(func(out), errors="coerce")
        if on_progress is not None:
            try:
                on_progress(i + 1, len(specs), spec.factor_id)
            except Exception:  # noqa: BLE001
                pass
    return out, reg.metadata_frame()
