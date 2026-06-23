"""舆情情绪因子：从 PIT 对齐的新闻条目计算 per-(ticker, trade_date) 特征并注册进因子库。

特征（按交易日聚合，PIT 对齐 available_time <= as_of）：
    sentiment_score      当日新闻极性均值（[-1,1]）。
    news_intensity       当日新闻条数 / 滚动均值 - 1（关注度异动）。
    sentiment_momentum   情绪分日度变化（diff）。
    sentiment_dispersion 当日新闻极性的离散度（std）。
    news_surprise        新闻量尖峰标志（count > mean + 2*std）。

``register_sentiment_factors(registry)`` 把上述特征以 ``FactorSpec`` 注册进因子库，
horizon_class=A_overnight_survivable，origin="sentiment"，且 source/mechanism 均带
「模型回算值，非该历史时点真实可得」的模型维前视警示。

``attach_sentiment(panel, news_items, cfg)`` 把日度情绪列按 (symbol, trade_date) 广播合并到
分钟面板：PIT 约束下，某交易日 D 只采用 available_date <= D 的新闻（同日或更早可得）。

中性化：暴露 market_cap 代理钩子（``neutralize_hint``），供下游横截面中性化使用；本模块
不直接做中性化（保持市场无关、面板由调用方提供）。

铁律：本模块可依赖 ``alphaforge.core`` / ``alphaforge.config`` + stdlib + numpy + pandas；
不依赖 kernel / apps / market。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from alphaforge.core.factors.registry import FactorRegistry, FactorSpec
from alphaforge.core.utils import get_logger, safe_div
from alphaforge.providers.sentiment.lexicon import MODEL_VERSION, polarity

log = get_logger("alphaforge.providers.sentiment.factors")

# 模型维前视警示（注入每个 FactorSpec.source 与 mechanism）。
LOOKAHEAD_CAVEAT: str = (
    "模型回算值，非该历史时点真实可得（migration.html §05 模型维前视）：情绪由当前词典模型对"
    "历史回算，PIT 仅以 available_time<=as_of 对齐，不代表该时点供应商真实发布的情绪分。"
)

# 输出的日度情绪列（attach_sentiment 广播到分钟面板的列）。
SENTIMENT_COLUMNS: tuple[str, ...] = (
    "sentiment_score",
    "news_intensity",
    "sentiment_momentum",
    "sentiment_dispersion",
    "news_surprise",
    "news_count",
)

_INTENSITY_WINDOW = 5   # news_intensity / news_surprise 的滚动窗（交易日）
_SURPRISE_K = 2.0       # 尖峰阈值：count > mean + K*std


def daily_sentiment_frame(news_items, model_version: str = MODEL_VERSION) -> pd.DataFrame:
    """把新闻条目聚合为 per-(ticker, available_date) 的日度情绪特征表。

    关键：按 ``available_date``（真实可得日）而非 ``time_published`` 聚合，使下游 PIT 对齐
    天然成立——某交易日 D 的情绪只汇总到 D 可得的新闻。

    返回列：ticker · trade_date(=available_date) · 上述 SENTIMENT_COLUMNS · model_version。
    无新闻时返回带列的空表。
    """
    cols = ["ticker", "trade_date", *SENTIMENT_COLUMNS, "model_version"]
    if not news_items:
        return pd.DataFrame(columns=cols)

    rows = []
    for it in news_items:
        pol = polarity(f"{getattr(it, 'title', '') or ''}. {getattr(it, 'body', '') or ''}")
        rows.append({
            "ticker": str(getattr(it, "ticker", "")).strip().upper(),
            # PIT：按真实可得日聚合（available_time 的日期部分）。
            "trade_date": str(getattr(it, "available_time", ""))[:10],
            "polarity": float(pol),
        })
    raw = pd.DataFrame(rows)
    raw = raw[raw["trade_date"].astype(bool) & raw["ticker"].astype(bool)]
    if raw.empty:
        return pd.DataFrame(columns=cols)

    g = raw.groupby(["ticker", "trade_date"], sort=True)
    daily = g["polarity"].agg(
        sentiment_score="mean",
        sentiment_dispersion="std",
        news_count="size",
    ).reset_index()
    daily["sentiment_dispersion"] = daily["sentiment_dispersion"].fillna(0.0)
    daily = daily.sort_values(["ticker", "trade_date"]).reset_index(drop=True)

    # 按 ticker 做交易日序的滚动 / 差分（trailing，PIT 安全）。
    def _per_ticker(sub: pd.DataFrame) -> pd.DataFrame:
        sub = sub.sort_values("trade_date").copy()
        cnt = sub["news_count"].astype(float)
        roll_mean = cnt.rolling(_INTENSITY_WINDOW, min_periods=1).mean()
        roll_std = cnt.rolling(_INTENSITY_WINDOW, min_periods=2).std().fillna(0.0)
        sub["news_intensity"] = safe_div(cnt, roll_mean) - 1.0
        sub["sentiment_momentum"] = sub["sentiment_score"].diff().fillna(0.0)
        sub["news_surprise"] = (cnt > (roll_mean + _SURPRISE_K * roll_std)).astype(float)
        return sub

    daily = (
        daily.groupby("ticker", group_keys=False, sort=False)[daily.columns.tolist()]
        .apply(_per_ticker)
        .reset_index(drop=True)
    )
    daily["news_intensity"] = daily["news_intensity"].fillna(0.0)
    daily["model_version"] = model_version
    return daily[cols]


def attach_sentiment(panel: pd.DataFrame, news_items, cfg=None) -> pd.DataFrame:
    """把日度情绪列按 (symbol, trade_date) 广播合并到分钟面板（PIT 对齐）。

    参数：
        panel:      分钟面板，至少含 ``symbol`` / ``trade_date`` 列。
        news_items: ``NewsItem`` 序列（或带 ticker/title/body/available_time 的对象）。
        cfg:        可选 ``AppConfig``；读取 ``cfg.sentiment.{enabled,model_version}``。
                    cfg=None 或 sentiment 未启用时，仍写入情绪列但全部填中性默认值。

    返回：原面板的副本，新增 SENTIMENT_COLUMNS 列。某 (symbol, trade_date) 无可得新闻时，
    情绪列填中性默认（score/momentum/dispersion=0，count/intensity=0，surprise=0）。

    PIT 说明：``daily_sentiment_frame`` 已按 available_date 聚合，合并键 trade_date 即可得日，
    因此交易日 D 的情绪仅来自 available_date<=D 的新闻；不引入未来信息。
    """
    out = panel.copy()
    enabled = True
    model_version = MODEL_VERSION
    if cfg is not None:
        enabled = bool(getattr(getattr(cfg, "sentiment", None), "enabled", True))
        model_version = str(getattr(getattr(cfg, "sentiment", None), "model_version", MODEL_VERSION))

    # 中性默认列（无新闻 / 未启用时的填充）。
    defaults = {
        "sentiment_score": 0.0, "news_intensity": 0.0, "sentiment_momentum": 0.0,
        "sentiment_dispersion": 0.0, "news_surprise": 0.0, "news_count": 0.0,
    }

    if not enabled or not news_items:
        for col, val in defaults.items():
            out[col] = val
        log.info("attach_sentiment：%s，情绪列填中性默认。",
                 "未启用" if not enabled else "无新闻条目")
        return out

    daily = daily_sentiment_frame(news_items, model_version=model_version)
    if daily.empty:
        for col, val in defaults.items():
            out[col] = val
        return out

    merged = out.merge(
        daily.drop(columns=["model_version"]).rename(columns={"ticker": "symbol"}),
        on=["symbol", "trade_date"], how="left",
    )
    for col, val in defaults.items():
        if col in merged.columns:
            merged[col] = merged[col].fillna(val)
        else:
            merged[col] = val
    merged.index = out.index
    log.info("attach_sentiment：合并 %d 个 (symbol,trade_date) 情绪键（model_version=%s）。",
             len(daily), model_version)
    return merged


def neutralize_hint(panel: pd.DataFrame) -> dict:
    """中性化钩子：返回情绪因子横截面中性化的建议（market_cap 代理）。

    本模块不直接中性化（面板由调用方提供、市场无关）。给出建议：以 ``amount`` 的滚动均值
    作 market_cap 代理列，下游中性化时回归剔除规模暴露。若面板缺 amount 则跳过。
    """
    has_amount = "amount" in panel.columns
    return {
        "neutralize": ["market_cap_proxy"],
        "market_cap_proxy": "rolling_mean(amount) 作市值代理（缺 amount 时跳过）",
        "available": bool(has_amount),
        "note": "情绪因子建议在横截面对 market_cap 代理中性化，剔除规模共线。" + (
            "" if has_amount else " 当前面板缺 amount，无法构造代理。"),
    }


def _make_sentiment_func(column: str):
    """构造取已 attach 的情绪列的因子函数；列缺失时返回全 NaN（提示先 attach_sentiment）。"""

    def _func(df: pd.DataFrame) -> pd.Series:
        if column not in df.columns:
            log.warning("情绪因子列 %s 不在面板中，请先调用 attach_sentiment。", column)
            return pd.Series(np.nan, index=df.index)
        return pd.to_numeric(df[column], errors="coerce")

    return _func


def register_sentiment_factors(registry: FactorRegistry, model_version: str = MODEL_VERSION) -> FactorRegistry:
    """把舆情情绪特征注册为 ``FactorSpec`` 因子（每个都带模型维前视警示）。

    horizon_class 统一 A_overnight_survivable（情绪可隔夜存活），origin="sentiment"，
    version 绑定情绪模型版本号，source 内含 LOOKAHEAD_CAVEAT。重复注册同 id 会抛错
    （由 registry.register 保证），调用方应在新注册表上调用或避免重复。
    """
    src = f"舆情子系统 / {model_version}；{LOOKAHEAD_CAVEAT}"

    specs: list[tuple[FactorSpec, str]] = [
        (FactorSpec(
            "news_sentiment_score", "sentiment", "A_overnight_survivable", 1,
            ("sentiment_score",), "mean(polarity(news), by trade_date)",
            "新闻极性均值，正面舆情倾向（模型回算值，PIT 按 available_time 对齐）。" + LOOKAHEAD_CAVEAT,
            default_direction=1, risk_tag="medium_turnover", source=src,
            version=model_version, origin="sentiment"),
         "sentiment_score"),
        (FactorSpec(
            "news_intensity", "sentiment", "A_overnight_survivable", _INTENSITY_WINDOW,
            ("news_intensity",), f"news_count / rolling_mean(news_count,{_INTENSITY_WINDOW}) - 1",
            "新闻关注度相对自身近期水平的异动。" + LOOKAHEAD_CAVEAT,
            default_direction=1, risk_tag="medium_turnover", source=src,
            version=model_version, origin="sentiment"),
         "news_intensity"),
        (FactorSpec(
            "news_sentiment_momentum", "sentiment", "A_overnight_survivable", 1,
            ("sentiment_momentum",), "diff(sentiment_score, by trade_date)",
            "情绪分日度变化（情绪动量）。" + LOOKAHEAD_CAVEAT,
            default_direction=1, risk_tag="medium_turnover", source=src,
            version=model_version, origin="sentiment"),
         "sentiment_momentum"),
        (FactorSpec(
            "news_sentiment_dispersion", "sentiment", "A_overnight_survivable", 1,
            ("sentiment_dispersion",), "std(polarity(news), by trade_date)",
            "当日新闻极性离散度，分歧大常伴随风险；默认反向。" + LOOKAHEAD_CAVEAT,
            default_direction=-1, risk_tag="risk_filter", source=src,
            version=model_version, origin="sentiment"),
         "sentiment_dispersion"),
        (FactorSpec(
            "news_surprise", "sentiment", "A_overnight_survivable", _INTENSITY_WINDOW,
            ("news_surprise",), f"1[news_count > mean + {_SURPRISE_K}*std (window={_INTENSITY_WINDOW})]",
            "新闻量尖峰标志（突发关注度）。" + LOOKAHEAD_CAVEAT,
            default_direction=1, risk_tag="high_turnover", source=src,
            version=model_version, origin="sentiment"),
         "news_surprise"),
    ]
    for spec, column in specs:
        registry.register(spec, _make_sentiment_func(column))
    log.info("注册 %d 个舆情情绪因子（origin=sentiment, version=%s）。", len(specs), model_version)
    return registry
