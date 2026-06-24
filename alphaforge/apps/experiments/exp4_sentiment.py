"""实验四 · 舆情情绪因子（当下只起步，先做管线与因子定义）。

A 股原版用财联社电报（CLS）构造题材级日度情绪强度/变化率/新闻量；本版适配美股：改用
``alphaforge.providers.sentiment`` 的多源新闻（Reuters / Bloomberg / WSJ MultiSourceNews）
+ 英文金融情绪词典派生的情绪因子 + CNN 风格 Fear & Greed 指数。保留实验骨架（情绪-收益 /
scaling law 风格的产物 dict）：随数据累积，情绪因子有效性如何变化。暂不要求完整结论。

模型维前视警示：本版美股情绪为「当前词典模型对历史回算」的结果，存在模型维前视
（migration.html §05），PIT 一律以 available_time <= as_of 对齐，不代表该历史时点供应商
真实发布的情绪分。
"""

from __future__ import annotations

import pandas as pd

from alphaforge.config import load_config
from alphaforge.providers.data.panel import build_panel
from alphaforge.providers.sentiment import (
    LOOKAHEAD_CAVEAT,
    SENTIMENT_COLUMNS,
    MultiSourceNews,
    daily_sentiment_frame,
    fear_greed_index,
)


def _next_day_return(panel: pd.DataFrame) -> pd.DataFrame:
    """从分钟面板取每只股票的日度收盘价，算次日收益（题材/个股收益代理，供 scaling 相关曲线）。"""
    if panel is None or not len(panel):
        return pd.DataFrame(columns=["ticker", "trade_date", "ret"])
    daily = (panel.sort_values(["symbol", "trade_date", "minute_index"])
             .groupby(["symbol", "trade_date"])["close_adj"].last().reset_index())
    daily = daily.sort_values(["symbol", "trade_date"])
    daily["ret"] = daily.groupby("symbol")["close_adj"].pct_change().groupby(daily["symbol"]).shift(-1)
    return daily.rename(columns={"symbol": "ticker"})[["ticker", "trade_date", "ret"]]


def _scaling_law_frame(sentiment: pd.DataFrame, returns: pd.DataFrame | None) -> dict:
    """scaling law 评估骨架（沿用 mfa.scaling_law_frame 形状）：按累计样本长度切片，看情绪
    因子（sentiment_score）与个股次日收益的相关性随数据量的变化。

    returns: 列 ticker/trade_date/ret（个股次日收益代理）。缺失时只给数据规模曲线。
    """
    if sentiment is None or sentiment.empty:
        return {"available": False, "note": "无舆情数据"}
    out: dict = {"available": True, "dimensions": {}}
    # A 股按「题材」分组；美股以「情绪维度（sentiment column）」组织 series，并对全样本
    # （ticker×day）做情绪强度 vs 次日收益的累计相关曲线。
    pooled = sentiment.copy()
    if returns is not None and not returns.empty:
        pooled = pooled.merge(returns, on=["ticker", "trade_date"], how="inner")
    pooled = pooled.sort_values(["trade_date", "ticker"]).reset_index(drop=True)

    by_day = sentiment.groupby("trade_date")
    out["dimensions"]["sentiment_score"] = {
        "dates": [str(d) for d in by_day.groups.keys()],
        "mean_sentiment": by_day["sentiment_score"].mean().round(4).tolist(),
        "total_news": by_day["news_count"].sum().astype(int).tolist(),
    }
    corr_curve = []
    if returns is not None and not returns.empty and len(pooled) >= 20:
        step = max(1, len(pooled) // 10)
        for k in range(20, len(pooled) + 1, step):
            sub = pooled.iloc[:k]
            if sub["sentiment_score"].std() > 0 and sub["ret"].std() > 0:
                c = sub["sentiment_score"].corr(sub["ret"])
                if pd.notna(c):
                    corr_curve.append({"n": int(k), "corr": round(float(c), 4)})
    out["scaling_corr_curve"] = corr_curve
    out["n_obs"] = int(len(pooled))
    return out


def run_exp4(start: str | None = None, end: str | None = None,
             sources: list[str] | None = None, cfg=None) -> dict:
    """美股舆情情绪实验：多源新闻 → 日度情绪因子 → scaling law 骨架 + Fear & Greed 指数。

    Args:
        start / end: 区间 'YYYY-MM-DD'。任一缺失时返回带说明的空产物。
        sources:     新闻来源子集（默认取 cfg.sentiment.sources，Reuters/Bloomberg/WSJ）。
        cfg:         可选 AppConfig；None 时 load_config()。
    """
    cfg = cfg or load_config()
    sources = sources or list(getattr(cfg.sentiment, "sources", ["reuters", "bloomberg", "wsj"]))
    base = {
        "experiment": "exp4_sentiment",
        "market": cfg.market.market_id,
        "sources": sources,
        "sentiment_columns": list(SENTIMENT_COLUMNS),
        "model_version": getattr(cfg.sentiment, "model_version", None),
        "lookahead_caveat": LOOKAHEAD_CAVEAT,
        "compliance_note": "对外只交付代码与字段 schema，不发布原始抓取数据。",
    }
    if not start or not end:
        return {**base, "available": False, "range": [start, end],
                "note": "未给定区间；传入 start/end 后重跑。"}

    # 1) 面板（供选池得到 tickers + 个股次日收益代理 + Fear&Greed 输入）
    try:
        panel, meta = build_panel(cfg, start, end)
    except Exception as e:  # noqa: BLE001 — 数据底座异常不应拖垮整步
        return {**base, "available": False, "range": [start, end],
                "note": f"面板构建失败：{e}"}
    if panel is None or not len(panel):
        return {**base, "available": False, "range": [start, end],
                "note": "区间内无可用面板数据。"}

    tickers = sorted(panel["symbol"].unique().tolist())
    benchmark = cfg.market.benchmark

    # 2) 多源新闻 → 日度情绪因子（PIT 按 available_date 聚合）
    aggregator = MultiSourceNews(sources=sources, seed=cfg.seed)
    news_items = aggregator.fetch(tickers, start, end)
    sentiment = daily_sentiment_frame(news_items, model_version=str(base["model_version"] or ""))

    if sentiment.empty:
        return {**base, "available": False, "range": [start, end],
                "n_news": int(len(news_items)), "tickers": tickers,
                "note": "区间内无新闻情绪记录。"}

    # 3) 情绪-收益 / scaling law 骨架（情绪强度 vs 个股次日收益的累计相关曲线）
    returns = _next_day_return(panel)
    scaling = _scaling_law_frame(sentiment, returns)

    # 4) 按情绪来源样本与个股的摘要（沿用原版 theme_summary 形状，维度换为来源/个股）
    by_ticker = {}
    for ticker, g in sentiment.groupby("ticker"):
        by_ticker[ticker] = {
            "n_days": int(len(g)),
            "total_news": int(g["news_count"].sum()),
            "avg_sentiment": round(float(g["sentiment_score"].mean()), 4),
            "avg_intensity": round(float(g["news_intensity"].mean()), 4),
        }

    # 5) CNN 风格 Fear & Greed 指数（公共情绪，PIT trailing；新闻分量并入）
    try:
        fg = fear_greed_index(panel, benchmark_symbol=benchmark, news_items=news_items)
        fear_greed = {"value": fg.get("value"), "label": fg.get("label"),
                      "components": fg.get("components"), "note": fg.get("note")}
    except Exception as e:  # noqa: BLE001
        fear_greed = {"value": None, "label": None, "error": str(e)}

    return {
        **base,
        "available": True,
        "range": [start, end],
        "n_tickers": len(tickers),
        "n_news": int(len(news_items)),
        "n_sentiment_rows": int(len(sentiment)),
        "ticker_summary": by_ticker,
        "scaling_law": scaling,
        "fear_greed": fear_greed,
    }
