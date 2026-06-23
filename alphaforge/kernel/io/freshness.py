"""数据新鲜度作为 kernel 健康信号（provider-agnostic）。

不同于 A 股 ``mfa/crawler/freshness.py``（运行前实时增量抓取 + 重新读盘诊断），本层把
"新鲜度"收敛为一个纯函数式的健康信号：直接消费 ``build_panel`` 已产出的 meta 字典
（覆盖天数 / 缺口 / 区间），据此判定行情覆盖是否充分，而不重新读取任何数据，也不发起
任何抓取。这样上层流水线可在不触发副作用的前提下，决定是阻断运行还是仅标注 DATA_GAP。

健康判定语义：
- 覆盖完整 → verdict "good"；
- 覆盖不足（存在缺口）→ verdict "warn"，由调用方选择阻断或继续并标注 DATA_GAP；
- 无交易日 / 无可用 meta → verdict "info"（无可判定，不视为失败）。

舆情新鲜度（news_coverage）可选传入，缺省时不参与判定。
"""

from __future__ import annotations

import datetime as _dt
from typing import Any

from alphaforge.core.utils import get_logger

log = get_logger("alphaforge.kernel.io.freshness")


def _today() -> str:
    return _dt.date.today().isoformat()


def _short(v: str | None, n: int = 40) -> str:
    v = v or ""
    return v if len(v) <= n else v[: n - 1] + "…"


def _market_health(panel_meta: dict) -> dict:
    """从 build_panel 的 meta 字典提炼行情覆盖健康信号（不读盘、不抓取）。"""
    n_all = int(panel_meta.get("trading_days_in_range") or 0)
    n_avail = int(panel_meta.get("minute_days_available") or 0)
    n_missing = int(panel_meta.get("minute_days_missing") or 0)
    # trading_days_in_range 缺省时，用 available + missing 兜底重建分母
    if n_all <= 0:
        n_all = n_avail + n_missing
    coverage_pct = round(n_avail / n_all, 4) if n_all else (None if n_avail == 0 else 1.0)

    # 缺口样本：优先 meta 已提供的样本字段，否则空列表（本层不重算）
    missing_sample = panel_meta.get("missing_dates_sample") or panel_meta.get("missing_dates") or []
    if isinstance(missing_sample, list):
        missing_sample = [str(d).replace("-", "") for d in missing_sample[:30]]
    else:
        missing_sample = []

    resolution = str(panel_meta.get("resolution") or "")
    source = panel_meta.get("source_kind") or ("行情面板" if not resolution else f"{resolution} 行情面板")

    if n_all == 0:
        verdict, level = "区间内无交易日", "info"
    elif n_missing == 0:
        verdict, level = "行情覆盖完整", "good"
    else:
        verdict, level = f"覆盖不足：缺 {n_missing} 个交易日（DATA_GAP），覆盖 {n_avail}/{n_all}", "warn"

    return {
        "source": source,
        "resolution": resolution,
        "trading_days_in_range": n_all,
        "minute_days_available": n_avail,
        "missing_days": n_missing,
        "missing_sample": missing_sample,
        "coverage_pct": coverage_pct,
        "verdict": verdict,
        "verdict_level": level,
    }


def _news_health(news_coverage: dict | None) -> dict | None:
    """从可选舆情覆盖字典提炼健康信号；未提供则返回 None（不参与判定）。"""
    if not news_coverage:
        return None
    requested = int(news_coverage.get("requested_days") or news_coverage.get("need") or 0)
    have = news_coverage.get("have_days")
    if have is None:
        have = news_coverage.get("have")
    missing = news_coverage.get("missing_days")
    if missing is None and requested:
        have_i = int(have or 0)
        missing = max(0, requested - have_i)
    have = int(have or 0)
    missing = int(missing or 0)
    overlap = news_coverage.get("overlap_pct")
    if overlap is None and requested:
        overlap = round(have / requested, 4)

    if requested == 0:
        verdict, level = "窗口无有效日历日", "info"
    elif missing == 0:
        verdict, level = "舆情窗口已完整覆盖", "good"
    else:
        verdict, level = f"舆情覆盖不足：缺 {missing} 天", "warn"

    return {
        "source": news_coverage.get("source") or "舆情",
        "requested_days": requested,
        "have_days": have,
        "missing_days": missing,
        "overlap_pct": overlap,
        "verdict": verdict,
        "verdict_level": level,
    }


def build_data_freshness(panel_meta: dict, news_coverage: dict | None = None) -> dict:
    """把 build_panel 的 meta（+可选舆情覆盖）汇总为一个 kernel 健康信号字典。

    纯函数：仅消费传入字典，不读盘、不抓取、不发起网络调用。覆盖不足时 verdict 标注
    warning，由调用方选择阻断或继续并标注 DATA_GAP，保持 provider-agnostic。

    返回结构：
      {
        "generated": ISO 时间戳,
        "window": {"start", "end", "today"},
        "market": {"coverage_pct", "missing_days", "verdict", "verdict_level", ...},
        "news":   {...} | None,
        "headline": 一行摘要,
        "level": 总体级别（bad > warn > good > info）,
      }
    """
    panel_meta = panel_meta or {}
    rng = panel_meta.get("range") or [None, None]
    start = rng[0] if len(rng) > 0 else None
    end = rng[1] if len(rng) > 1 else None

    market = _market_health(panel_meta)
    news = _news_health(news_coverage)

    levels = [market.get("verdict_level", "info")]
    if news is not None:
        levels.append(news.get("verdict_level", "info"))
    overall = "bad" if "bad" in levels else "warn" if "warn" in levels else "good" if "good" in levels else "info"

    parts = [f"行情：{_short(market.get('verdict'))}"]
    if news is not None:
        parts.append(f"舆情：{_short(news.get('verdict'))}")
    headline = "；".join(parts)

    out: dict[str, Any] = {
        "generated": _dt.datetime.now().isoformat(timespec="seconds"),
        "window": {"start": start, "end": end, "today": _today()},
        "market": market,
        "news": news,
        "headline": headline,
        "level": overall,
    }
    return out
