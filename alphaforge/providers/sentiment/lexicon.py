"""英文金融情绪词典（Loughran-McDonald 风格）+ 否定处理 + 极性打分。

提供手工整理的金融正/负词表（各 80+ 词），对英文财经文本做基于词典的极性打分，
输出 ``polarity(text) -> float`` ∈ [-1,1]，以及批量 ``score_items(items) -> list[float]``。
模型版本号（``MODEL_VERSION``）随词典内容固化，供内容寻址缓存与因子版本标注。

设计取向：词典法是轻量近似，不替代严谨金融 NLP；但确定性、可复现、可离线，适合作为
舆情子系统的基线打分器。否定处理：对正/负词前 ``NEGATION_WINDOW`` 个 token 内出现否定词
（not / no / never / without / fails to …）的情形翻转极性，缓解 "not strong" 误判。

铁律：本模块只依赖 stdlib + numpy（实际仅用 stdlib）；无外部资源、无网络。
"""

from __future__ import annotations

import re

from alphaforge.core.utils import content_hash

# --- 金融正向词（看多 / 利好）。Loughran-McDonald 风格，手工整理，去除明显歧义词。 ---
POSITIVE_WORDS: tuple[str, ...] = (
    "beat", "beats", "beating", "surge", "surges", "surged", "surging",
    "upgrade", "upgrades", "upgraded", "record", "records", "strong", "stronger",
    "strength", "raise", "raises", "raised", "rally", "rallies", "rallied",
    "gain", "gains", "gained", "jump", "jumps", "jumped", "soar", "soars", "soared",
    "rise", "rises", "rose", "rising", "climb", "climbs", "climbed", "advance", "advanced",
    "outperform", "outperforms", "outperformed", "growth", "grow", "grows", "growing",
    "profit", "profits", "profitable", "boost", "boosts", "boosted",
    "robust", "solid", "improve", "improves", "improved", "improving", "improvement",
    "expand", "expands", "expanded", "expansion", "accelerate", "accelerates", "accelerating",
    "exceed", "exceeds", "exceeded", "exceeding", "outpace", "outpaced",
    "bullish", "optimistic", "upbeat", "favorable", "positive", "rebound", "rebounds", "rebounded",
    "win", "wins", "won", "winning", "award", "awarded", "contract", "dividend", "buyback",
    "approve", "approves", "approved", "approval", "breakthrough", "milestone",
    "demand", "momentum", "recovery", "recover", "recovered", "high", "highs", "topped",
    "upturn", "upside", "tailwind", "tailwinds", "premium", "lucrative", "leadership",
    "efficient", "efficiency", "innovative", "innovation", "resilient", "resilience",
    "surpass", "surpassed", "rebounding", "soaring", "thriving", "flourish",
)

# --- 金融负向词（看空 / 利空）。 ---
NEGATIVE_WORDS: tuple[str, ...] = (
    "miss", "misses", "missed", "missing", "plunge", "plunges", "plunged", "plunging",
    "downgrade", "downgrades", "downgraded", "probe", "probes", "lawsuit", "lawsuits",
    "cut", "cuts", "cutting", "weak", "weaker", "weakness", "recall", "recalls", "recalled",
    "fall", "falls", "fell", "falling", "drop", "drops", "dropped", "decline", "declines", "declined",
    "slump", "slumps", "slumped", "tumble", "tumbles", "tumbled", "slide", "slides", "slid",
    "loss", "losses", "lose", "loses", "lost", "losing", "deficit", "shortfall",
    "underperform", "underperforms", "underperformed", "bearish", "pessimistic", "downbeat",
    "warn", "warns", "warned", "warning", "concern", "concerns", "concerned",
    "risk", "risks", "risky", "volatile", "volatility", "uncertain", "uncertainty",
    "default", "defaults", "defaulted", "bankrupt", "bankruptcy", "insolvent", "insolvency",
    "layoff", "layoffs", "fraud", "scandal", "investigation", "investigate", "investigated",
    "fine", "fined", "penalty", "penalties", "sanction", "sanctions", "litigation",
    "slowdown", "slowing", "slow", "stall", "stalls", "stalled", "stagnant", "stagnation",
    "deteriorate", "deteriorates", "deteriorated", "deterioration", "worsen", "worsens", "worsened",
    "sell-off", "selloff", "crash", "crashes", "crashed", "collapse", "collapses", "collapsed",
    "negative", "unfavorable", "headwind", "headwinds", "pressure", "pressured", "disappoint",
    "disappoints", "disappointed", "disappointing", "weakening", "delay", "delays", "delayed",
    "halt", "halts", "halted", "suspend", "suspended", "suspension", "low", "lows", "downturn",
)

# 否定词：出现在正/负词左侧窗口内时翻转该命中词的极性。
NEGATION_WORDS: frozenset[str] = frozenset({
    "not", "no", "never", "without", "none", "cannot", "cant", "couldnt", "wont", "wouldnt",
    "isnt", "arent", "wasnt", "werent", "dont", "doesnt", "didnt", "neither", "nor", "fails",
    "fail", "failed", "failing", "lack", "lacks", "lacked", "lacking", "hardly", "barely",
})

NEGATION_WINDOW: int = 3  # 否定词向右影响的 token 数

_POS_SET: frozenset[str] = frozenset(POSITIVE_WORDS)
_NEG_SET: frozenset[str] = frozenset(NEGATIVE_WORDS)

# 模型版本：随词典与算法内容固化（内容寻址）。任何词表/窗口/算法变化都会改变它。
MODEL_VERSION: str = "lexicon-en-fin-v1+" + content_hash(
    sorted(POSITIVE_WORDS), sorted(NEGATIVE_WORDS), sorted(NEGATION_WORDS), NEGATION_WINDOW
)[:10]

# 文本切词：保留字母与连字符内的撇号，剔除标点；apostrophe 去掉以匹配 dont/isnt 形式。
_TOKEN_RE = re.compile(r"[a-z][a-z\-]*")


def lexicon_size() -> dict[str, int]:
    """返回词典规模：正/负/否定词数与去重总数。"""
    return {
        "positive": len(_POS_SET),
        "negative": len(_NEG_SET),
        "negation": len(NEGATION_WORDS),
        "total": len(_POS_SET | _NEG_SET),
        "model_version": MODEL_VERSION,
    }


def _tokenize(text: str) -> list[str]:
    """小写化、去撇号、按非字母切词。"""
    if not isinstance(text, str) or not text:
        return []
    lowered = text.lower().replace("'", "").replace("’", "")
    return _TOKEN_RE.findall(lowered)


def polarity(text: str) -> float:
    """文本极性 ∈ [-1,1]：(正命中 - 负命中) / (正命中 + 负命中)，含否定翻转。

    无情绪词时返回 0.0（中性）。否定窗口内的命中词极性翻转（如 "not strong" 记负、
    "no loss" 记正）。结果为净极性占比，与文本长度无关。
    """
    tokens = _tokenize(text)
    if not tokens:
        return 0.0
    pos = 0
    neg = 0
    for i, tok in enumerate(tokens):
        is_pos = tok in _POS_SET
        is_neg = tok in _NEG_SET
        if not (is_pos or is_neg):
            continue
        # 检查左侧窗口内是否有否定词。
        lo = max(0, i - NEGATION_WINDOW)
        negated = any(tokens[j] in NEGATION_WORDS for j in range(lo, i))
        polarity_pos = is_pos
        if negated:
            polarity_pos = not polarity_pos  # 翻转
        if polarity_pos:
            pos += 1
        else:
            neg += 1
    total = pos + neg
    if total == 0:
        return 0.0
    return (pos - neg) / total


def score_items(items) -> list[float]:
    """对一批 ``NewsItem`` 批量打分：每条用 title + body 计极性，返回 list[float]。

    接受任何带 ``title`` 与 ``body`` 属性的对象序列（解耦于 news.NewsItem 的具体类型）。
    """
    out: list[float] = []
    for it in items:
        title = getattr(it, "title", "") or ""
        body = getattr(it, "body", "") or ""
        out.append(polarity(f"{title}. {body}"))
    return out
