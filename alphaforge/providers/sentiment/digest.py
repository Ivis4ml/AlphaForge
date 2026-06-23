"""美股新闻 digest：把区间内新闻聚成 themes / timeline / headlines / thinking / summary。

镜像 A 股 ``news_digest.build_news_digest`` 的输出形态，但针对英文财经新闻与美股来源：
按主题（按 ticker + 关键词聚类）汇总热度/情绪/趋势，给整体时间线（逐日新闻量 + 平均情绪），
挑代表性头条，生成一串可读的「思考步骤」（thinking）与一段离线确定性摘要（summary）。
LLM 改写为可选项，默认 offline（不调用任何外部模型，保证确定性、可离线）。

模型维前视警示（migration.html §05）：新闻情绪为词典法 + 供应商回算，存在模型维前视；
digest 的 ``note`` 与 ``thinking`` 均显式声明「模型回算值，非该历史时点真实可得」。

铁律：本模块可依赖 ``alphaforge.core`` / ``alphaforge.config`` + stdlib + numpy + pandas；
不依赖 kernel / apps / market。
"""

from __future__ import annotations

import numpy as np

from alphaforge.core.utils import get_logger
from alphaforge.providers.sentiment.factors import LOOKAHEAD_CAVEAT
from alphaforge.providers.sentiment.lexicon import MODEL_VERSION, polarity

log = get_logger("alphaforge.providers.sentiment.digest")

# 主题关键词（英文金融题材）。命中任一关键词即归入该主题；一条可命中多个主题。
THEMES: dict[str, tuple[str, ...]] = {
    "earnings": ("earnings", "estimate", "estimates", "revenue", "profit", "guidance", "eps", "quarter"),
    "analyst_action": ("upgrade", "downgrade", "rating", "analyst", "price target", "initiate"),
    "M&A": ("merger", "acquisition", "acquire", "buyout", "takeover", "deal"),
    "legal_regulatory": ("probe", "lawsuit", "investigation", "fine", "sanction", "litigation", "antitrust"),
    "product_ops": ("product", "recall", "launch", "contract", "layoff", "layoffs", "factory", "supply"),
    "capital_return": ("dividend", "buyback", "repurchase", "split"),
    "price_action": ("surge", "plunge", "rally", "slump", "tumble", "jump", "soar", "crash", "rebound"),
}


def _theme_of(text: str) -> list[str]:
    low = text.lower()
    return [name for name, kws in THEMES.items() if any(k in low for k in kws)]


def _trend_label(values: list[float]) -> str:
    """由情绪序列的日度变化均值给出趋势标签。"""
    if len(values) < 2:
        return "flat"
    diffs = [b - a for a, b in zip(values[:-1], values[1:])]
    m = float(np.mean(diffs)) if diffs else 0.0
    if not np.isfinite(m) or abs(m) < 1e-9:
        return "flat"
    return "warming" if m > 0 else "cooling"


def build_news_digest(news_items, start: str, end: str, fear_greed: dict | None = None,
                      provider: str = "offline", model: str = "", max_headlines: int = 12) -> dict:
    """构建新闻 digest。

    参数：
        news_items:  ``NewsItem`` 序列（或带 source/ticker/title/body/time_published/
                     available_time 属性的对象）。
        start, end:  区间端点（YYYY-MM-DD），仅用于标注与提示。
        fear_greed:  可选 ``fear_greed_index`` 的返回 dict，纳入摘要。
        provider:    "offline"（默认，确定性）或外部 LLM provider 名（本环境通常仍走 offline）。
        model:       LLM 模型名（provider != offline 时使用）。
        max_headlines: 代表性头条上限。

    返回 dict（镜像源形态）：available · range · provider · used_llm · n_news · n_days ·
    themes · timeline · headlines · thinking · summary · note · model_version · fear_greed。
    """
    if not news_items:
        return {
            "available": False, "range": [start, end], "provider": provider, "used_llm": False,
            "n_news": 0, "n_days": 0, "themes": [], "timeline": [], "headlines": [],
            "thinking": [f"区间 {start} ~ {end} 未找到新闻条目。"],
            "summary": f"区间 {start} ~ {end} 无可用新闻。",
            "note": "无新闻数据。" + LOOKAHEAD_CAVEAT, "model_version": MODEL_VERSION,
            "fear_greed": _fg_brief(fear_greed),
        }

    # 标准化每条：极性 + 名义日 + 主题。
    recs = []
    for it in news_items:
        title = str(getattr(it, "title", "") or "")
        body = str(getattr(it, "body", "") or "")
        pol = polarity(f"{title}. {body}")
        day = str(getattr(it, "time_published", ""))[:10]
        recs.append({
            "source": str(getattr(it, "source", "")),
            "ticker": str(getattr(it, "ticker", "")).strip().upper(),
            "date": day,
            "time": str(getattr(it, "time_published", "")),
            "title": title,
            "pol": float(pol),
            "themes": _theme_of(f"{title} {body}"),
        })
    recs = [r for r in recs if r["date"]]
    n_news = len(recs)
    n_days = len({r["date"] for r in recs})

    # 整体时间线（逐日新闻量 + 平均极性）。
    by_day: dict[str, list[float]] = {}
    for r in recs:
        by_day.setdefault(r["date"], []).append(r["pol"])
    timeline = [
        {"date": d, "count": len(pols), "sentiment": round(float(np.mean(pols)), 3)}
        for d, pols in sorted(by_day.items())
    ]

    # 主题聚合。
    by_theme: dict[str, list[dict]] = {}
    for r in recs:
        for th in r["themes"]:
            by_theme.setdefault(th, []).append(r)
    themes_out: list[dict] = []
    for theme, items in by_theme.items():
        per_day: dict[str, list[float]] = {}
        for r in items:
            per_day.setdefault(r["date"], []).append(r["pol"])
        spark = [{"date": d, "count": len(p), "sentiment": round(float(np.mean(p)), 3)}
                 for d, p in sorted(per_day.items())]
        day_means = [s["sentiment"] for s in spark]
        themes_out.append({
            "theme": theme,
            "total_news": len(items),
            "avg_sentiment": round(float(np.mean([r["pol"] for r in items])), 3),
            "latest_sentiment": round(float(day_means[-1]), 3) if day_means else 0.0,
            "trend": _trend_label(day_means),
            "spark": spark[-30:],
        })
    themes_out.sort(key=lambda t: t["total_news"], reverse=True)

    # 代表性头条：按极性绝对值降序（最强信号优先）。
    head = sorted(recs, key=lambda r: abs(r["pol"]), reverse=True)[:max_headlines]
    headlines = [{
        "date": r["date"], "time": r["time"], "source": r["source"], "ticker": r["ticker"],
        "title": r["title"][:120], "polarity": round(r["pol"], 3),
    } for r in head]

    # thinking：可读推理步骤。
    sources = sorted({r["source"] for r in recs})
    top = themes_out[0] if themes_out else None
    thinking = [
        f"读取美股新闻 {n_news} 条，覆盖 {n_days} 个交易日（{start} ~ {end}），来源：{', '.join(sources)}。",
        "用英文金融情绪词典（beat/surge/upgrade… 记正，miss/plunge/downgrade… 记负，含否定翻转）对每条计净极性，再按主题关键词归类。",
    ]
    if top:
        thinking.append(
            f"热度最高主题为「{top['theme']}」：{top['total_news']} 条，平均情绪 "
            f"{top['avg_sentiment']:+.3f}，近端 {top['trend']}。")
    if len(themes_out) > 1:
        names = ", ".join(t["theme"] for t in themes_out[:3])
        thinking.append(f"覆盖主题：{names}。情绪可作分钟线因子的横截面调权辅助信号。")
    if fear_greed and fear_greed.get("value") is not None:
        thinking.append(f"结合 Fear & Greed 指数：{fear_greed['value']}（{fear_greed['label']}）。")
    thinking.append(
        "注意：情绪为词典法近似且含供应商模型回算——" + LOOKAHEAD_CAVEAT)

    # 离线确定性摘要。
    summary = _offline_summary(n_news, n_days, themes_out, fear_greed)
    used_llm = False
    if provider and provider != "offline":
        llm_text = _llm_summary(provider, model, start, end, n_news, themes_out, fear_greed)
        if llm_text:
            summary, used_llm = llm_text.strip(), True

    return {
        "available": True, "range": [start, end], "provider": provider, "used_llm": used_llm,
        "n_news": n_news, "n_days": n_days,
        "themes": themes_out, "timeline": timeline, "headlines": headlines,
        "thinking": thinking, "summary": summary,
        "note": (
            "主题情绪为英文词典法近似（不替代严谨金融 NLP）。" + LOOKAHEAD_CAVEAT
            + " 对外仅交付代码与字段 schema，不发布原始抓取数据（受平台 ToS 约束）。"
        ),
        "model_version": MODEL_VERSION,
        "fear_greed": _fg_brief(fear_greed),
    }


def _fg_brief(fear_greed: dict | None) -> dict | None:
    if not fear_greed:
        return None
    return {"value": fear_greed.get("value"), "label": fear_greed.get("label")}


def _offline_summary(n_news: int, n_days: int, themes: list[dict], fear_greed: dict | None) -> str:
    fg = ""
    if fear_greed and fear_greed.get("value") is not None:
        fg = f" Fear & Greed 指数 {fear_greed['value']}（{fear_greed['label']}）。"
    if not themes:
        return f"区间内共 {n_news} 条新闻、{n_days} 个交易日，未匹配到预设主题。{fg}"
    parts = [f"{t['theme']}（{t['total_news']} 条，情绪 {t['avg_sentiment']:+.3f}，{t['trend']}）"
             for t in themes[:3]]
    tone = "positive" if themes[0]["avg_sentiment"] >= 0 else "negative"
    return (f"区间内共 {n_news} 条美股新闻、{n_days} 个交易日。按热度排序的主题："
            + "；".join(parts) + f"。整体情绪偏 {tone}，可作为分钟线策略的辅助调权信号。{fg}")


def _llm_summary(provider: str, model: str, start: str, end: str, n_news: int,
                 themes: list[dict], fear_greed: dict | None) -> str | None:
    """可选 LLM 摘要钩子。本环境默认无 kernel.llm 依赖，导入失败时返回 None（回退离线）。

    严格不依赖 kernel（铁律）：仅在 provider 显式非 offline 且能动态定位到 LLM 客户端时尝试；
    任何缺失都安全回退到离线摘要，digest 仍确定性可用。
    """
    try:  # 动态、可选：不在模块顶层 import，避免对 kernel 形成硬依赖。
        import importlib

        llm = importlib.import_module("alphaforge.kernel.llm")
    except Exception:  # noqa: BLE001
        log.debug("LLM provider 不可用，digest 摘要回退离线确定性版本。")
        return None
    if not getattr(llm, "available", lambda *_: False)(provider):
        return None
    agg = "\n".join(
        f"- {t['theme']}: {t['total_news']} news, avg sentiment {t['avg_sentiment']:+.3f}, trend {t['trend']}"
        for t in themes[:6])
    fg_line = ""
    if fear_greed and fear_greed.get("value") is not None:
        fg_line = f"\nFear & Greed index: {fear_greed['value']} ({fear_greed['label']})."
    prompt = (
        f"Below is theme-aggregated US equity news sentiment for {start}~{end} (total {n_news} items):\n"
        f"{agg}{fg_line}\n\n"
        "In 3-4 sentences, objectively summarize the market sentiment regime. Do not invent numbers, "
        "do not add disclaimers.")
    try:
        return llm.complete(prompt, "You are a rigorous financial analyst; answer only from the given stats.",
                            provider, model, timeout=90)
    except Exception:  # noqa: BLE001
        return None
