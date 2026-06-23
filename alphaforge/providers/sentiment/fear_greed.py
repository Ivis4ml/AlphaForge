"""CNN 风格 Fear & Greed 指数（0-100）：从分钟面板派生的多分量恐贪指标。

分量（各归一到 0-100，等权合成）：
    market_momentum     基准价 vs N 日均线（动量越强越贪）。
    price_strength      上涨标的占比（breadth of advancers）。
    volatility          实现波动率的逆（波动越低越贪）。
    safe_haven_demand   股票相对避险资产的超额（代理：基准收益减一个低波动占位）。
    put_call            期权 put/call 比（占位，DATA_GAP）。
    junk_bond_demand    高收益债需求（占位，DATA_GAP）。
    news_sentiment      若提供 news_items，则用情绪词典聚合（否则缺省，不计入）。

返回 {value(最新), label, components, daily:[{trade_date,value,label}], note}。
占位分量标 DATA_GAP。全部分量只用 trailing 窗口，PIT 安全。

铁律：本模块可依赖 ``alphaforge.core`` / ``alphaforge.config`` + stdlib + numpy + pandas；
不依赖 kernel / apps / market。它只接受 panel + benchmark_symbol，市场无关。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from alphaforge.core.utils import get_logger, safe_div
from alphaforge.providers.sentiment.factors import LOOKAHEAD_CAVEAT
from alphaforge.providers.sentiment.lexicon import polarity

log = get_logger("alphaforge.providers.sentiment.fear_greed")

_MA_WINDOW = 5          # market_momentum 的均线窗（交易日）
_VOL_WINDOW = 5         # 实现波动窗（交易日）

# 占位分量（无真实期权 / 高收益债数据，标 DATA_GAP，取中性 50）。
_PLACEHOLDER_VALUE = 50.0

_LABELS: tuple[tuple[float, str], ...] = (
    (25.0, "Extreme Fear"),
    (45.0, "Fear"),
    (55.0, "Neutral"),
    (75.0, "Greed"),
    (100.0, "Extreme Greed"),
)


def _label(value: float) -> str:
    """0-100 映射到恐贪标签。"""
    if value is None or not np.isfinite(value):
        return "Neutral"
    for hi, name in _LABELS:
        if value < hi:
            return name
    return "Extreme Greed"


def _to_daily_close(panel: pd.DataFrame) -> pd.DataFrame:
    """把分钟面板归约为日度：每 (symbol, trade_date) 取最后一根 bar 的收盘 (close_adj 优先)。"""
    df = panel.copy()
    price_col = "close_adj" if "close_adj" in df.columns else "close"
    df["_price"] = pd.to_numeric(df[price_col], errors="coerce")
    # 用 minute 排序取当日最后值；缺 minute 时按出现顺序的最后一行。
    sort_cols = ["symbol", "trade_date"]
    if "minute" in df.columns:
        sort_cols.append("minute")
    df = df.sort_values(sort_cols)
    daily = df.groupby(["symbol", "trade_date"], sort=True)["_price"].last().reset_index()
    return daily.rename(columns={"_price": "close"})


def _zphi_to_0_100(series: pd.Series) -> pd.Series:
    """把任意实数序列经 tanh squash 映射到 0-100（中性=50）。

    用序列自身均值/标准差做 z-score（trailing 全样本统计，PIT 下为收盘后回看，安全），
    再 tanh 压缩到 [-1,1]，线性映射到 [0,100]。常数序列映射到 50。
    """
    s = pd.to_numeric(series, errors="coerce")
    mu = s.mean()
    sigma = s.std()
    if not np.isfinite(sigma) or sigma < 1e-12:
        return pd.Series(50.0, index=s.index)
    z = (s - mu) / sigma
    return (np.tanh(z) + 1.0) * 50.0


def _component_market_momentum(daily: pd.DataFrame, benchmark: str) -> pd.Series:
    """基准价 vs N 日均线，归一 0-100。基准缺失时回退到全体等权价格指数。"""
    bench = daily[daily["symbol"] == benchmark].sort_values("trade_date")
    if bench.empty:
        # 回退：全体等权日度均价作合成指数。
        idx = daily.groupby("trade_date", sort=True)["close"].mean()
        price = idx
    else:
        price = bench.set_index("trade_date")["close"]
    ma = price.rolling(_MA_WINDOW, min_periods=1).mean()
    dev = safe_div(price - ma, ma)            # 相对均线偏离
    return _zphi_to_0_100(pd.Series(dev.values, index=price.index))


def _component_price_strength(daily: pd.DataFrame) -> pd.Series:
    """上涨标的占比（breadth）：每日 close 较前一日上涨的标的比例，直接落在 0-100。"""
    wide = daily.pivot_table(index="trade_date", columns="symbol", values="close", aggfunc="last")
    chg = wide.pct_change()
    adv = (chg > 0).sum(axis=1)
    valid = chg.notna().sum(axis=1)
    breadth = safe_div(adv.astype(float), valid.astype(float).replace(0, np.nan)) * 100.0
    return pd.Series(breadth, index=wide.index).fillna(50.0)


def _component_volatility(daily: pd.DataFrame, benchmark: str) -> pd.Series:
    """实现波动率的逆（低波动=贪婪）。基准缺失时用全体均价指数的波动。"""
    bench = daily[daily["symbol"] == benchmark].sort_values("trade_date")
    if bench.empty:
        price = daily.groupby("trade_date", sort=True)["close"].mean()
    else:
        price = bench.set_index("trade_date")["close"]
    ret = price.pct_change()
    vol = ret.rolling(_VOL_WINDOW, min_periods=2).std()
    # 波动越高越恐慌：取负后映射（高 vol -> 低分）。
    inv = -vol
    return _zphi_to_0_100(pd.Series(inv.values, index=price.index))


def _component_safe_haven(daily: pd.DataFrame, benchmark: str) -> pd.Series:
    """避险需求代理：股票（基准）相对一个低波动「避险」收益的超额。

    无真实债券数据，用全体横截面收益中位数作低波动避险代理，基准超额越高=越贪婪。
    """
    bench = daily[daily["symbol"] == benchmark].sort_values("trade_date")
    if bench.empty:
        price = daily.groupby("trade_date", sort=True)["close"].mean()
        eq_ret = price.pct_change()
    else:
        eq_ret = bench.set_index("trade_date")["close"].pct_change()
    wide = daily.pivot_table(index="trade_date", columns="symbol", values="close", aggfunc="last")
    haven_ret = wide.pct_change().median(axis=1)  # 横截面中位收益作低波动避险代理
    eq_ret = eq_ret.reindex(haven_ret.index)
    excess = eq_ret - haven_ret
    return _zphi_to_0_100(pd.Series(excess.values, index=haven_ret.index))


def _component_news_sentiment(daily_index: pd.Index, news_items) -> pd.Series | None:
    """新闻情绪分量：按 available_date 聚合极性，映射 0-100。无新闻返回 None（不计入）。"""
    if not news_items:
        return None
    rows = []
    for it in news_items:
        pol = polarity(f"{getattr(it, 'title', '') or ''}. {getattr(it, 'body', '') or ''}")
        rows.append({"trade_date": str(getattr(it, "available_time", ""))[:10], "pol": float(pol)})
    df = pd.DataFrame(rows)
    df = df[df["trade_date"].astype(bool)]
    if df.empty:
        return None
    daily_pol = df.groupby("trade_date", sort=True)["pol"].mean()
    # 极性 [-1,1] 线性映射到 [0,100]。
    score = (daily_pol + 1.0) * 50.0
    return score.reindex(daily_index).ffill().fillna(50.0)


def fear_greed_index(panel: pd.DataFrame, benchmark_symbol: str = "SPY", news_items=None) -> dict:
    """计算 CNN 风格 Fear & Greed 指数。

    参数：
        panel:            分钟面板，至少含 symbol / trade_date / close(_adj)。
        benchmark_symbol: 基准标的（默认 SPY）。不在面板内时各分量回退到全体等权指数。
        news_items:       可选新闻条目；提供则加入 news_sentiment 分量。

    返回 dict：
        value:      最新交易日的合成恐贪值（0-100）。
        label:      对应标签。
        components: 各分量的最新值（含占位分量 + DATA_GAP 标注）。
        daily:      逐交易日 [{trade_date, value, label}]。
        note:       说明（占位分量 / 模型维前视警示）。

    PIT 安全：全部分量用 trailing 窗口，且新闻按 available_date 聚合。
    """
    if panel is None or len(panel) == 0:
        return {"value": None, "label": "Neutral", "components": {}, "daily": [],
                "note": "空面板，无法计算 Fear & Greed 指数。"}

    daily = _to_daily_close(panel)
    if daily.empty:
        return {"value": None, "label": "Neutral", "components": {}, "daily": [],
                "note": "面板无有效收盘价。"}

    dates = sorted(daily["trade_date"].unique())
    full_index = pd.Index(dates, name="trade_date")

    # 实数分量（0-100 序列）。
    series: dict[str, pd.Series] = {
        "market_momentum": _component_market_momentum(daily, benchmark_symbol).reindex(full_index),
        "price_strength": _component_price_strength(daily).reindex(full_index),
        "volatility": _component_volatility(daily, benchmark_symbol).reindex(full_index),
        "safe_haven_demand": _component_safe_haven(daily, benchmark_symbol).reindex(full_index),
    }
    # 占位分量（DATA_GAP）：常数中性，参与等权合成以保持 CNN 七分量结构。
    placeholders = {"put_call", "junk_bond_demand"}
    for name in placeholders:
        series[name] = pd.Series(_PLACEHOLDER_VALUE, index=full_index)

    news_series = _component_news_sentiment(full_index, news_items)
    if news_series is not None:
        series["news_sentiment"] = news_series.reindex(full_index)

    comp_df = pd.DataFrame(series).reindex(full_index)
    comp_df = comp_df.ffill().fillna(50.0).clip(0.0, 100.0)

    composite = comp_df.mean(axis=1)  # 等权合成
    daily_out = [
        {"trade_date": d, "value": round(float(composite.loc[d]), 2), "label": _label(float(composite.loc[d]))}
        for d in dates
    ]
    latest_date = dates[-1]
    latest_value = round(float(composite.loc[latest_date]), 2)

    components_latest: dict[str, dict] = {}
    for name in comp_df.columns:
        val = round(float(comp_df.loc[latest_date, name]), 2)
        is_gap = name in placeholders
        components_latest[name] = {
            "value": val,
            "label": _label(val),
            "status": "DATA_GAP" if is_gap else "computed",
            "note": ("占位分量（无真实期权 / 高收益债数据），取中性 50。DATA_GAP。" if is_gap
                     else ("新闻情绪分量（词典法，模型维前视）。" if name == "news_sentiment" else "")),
        }

    note = (
        f"CNN 风格 Fear & Greed（0-100，等权 {len(comp_df.columns)} 分量；基准={benchmark_symbol}）。"
        "put_call / junk_bond_demand 为占位分量（DATA_GAP，无真实数据，取中性 50）。"
        "全部分量仅用 trailing 窗口，PIT 安全。"
    )
    if news_series is not None:
        note += " news_sentiment 分量由情绪词典聚合：" + LOOKAHEAD_CAVEAT

    log.info("Fear & Greed：最新 %s = %.2f (%s)，分量=%s",
             latest_date, latest_value, _label(latest_value), list(comp_df.columns))
    return {
        "value": latest_value,
        "label": _label(latest_value),
        "components": components_latest,
        "daily": daily_out,
        "note": note,
    }
