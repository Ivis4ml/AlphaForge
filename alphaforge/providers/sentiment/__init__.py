"""美股舆情 / 公共情绪子系统（migration.html §05 模型维前视）。

从 A 股舆情框架移植并适配为英文金融情绪 + 美股来源（Reuters / Bloomberg / WSJ）：
新闻源抽象 + 合成数据、情绪词典、情绪因子（注册进同一因子库）、Fear & Greed 指数、
以及供 agent 消费的 news digest。

铁律：本子系统市场无关——只接受 panel + benchmark_symbol 作参数，可依赖
``alphaforge.core`` / ``alphaforge.config`` + stdlib + numpy + pandas；不依赖
``alphaforge.kernel`` / ``alphaforge.apps`` / ``alphaforge.market``。

模型维前视贯穿全模块：任何情绪派生因子与 digest 都标注「模型回算值，非该历史时点真实
可得」，PIT 一律按 ``available_time <= as_of`` 对齐，情绪模型版本随词典内容固化
（内容寻址，``lexicon.MODEL_VERSION``）。

- ``news``        NewsItem / NewsSource / Reuters·Bloomberg·Wsj 合成源 / MultiSourceNews。
- ``lexicon``     英文金融情绪词典 + 否定处理 + polarity / score_items。
- ``factors``     情绪因子计算 + attach_sentiment + register_sentiment_factors。
- ``fear_greed``  CNN 风格 Fear & Greed 指数。
- ``digest``      build_news_digest（themes / timeline / headlines / thinking / summary）。
"""

from __future__ import annotations

from alphaforge.providers.sentiment.digest import build_news_digest
from alphaforge.providers.sentiment.factors import (
    LOOKAHEAD_CAVEAT,
    SENTIMENT_COLUMNS,
    attach_sentiment,
    daily_sentiment_frame,
    neutralize_hint,
    register_sentiment_factors,
)
from alphaforge.providers.sentiment.fear_greed import fear_greed_index
from alphaforge.providers.sentiment.lexicon import (
    MODEL_VERSION,
    NEGATIVE_WORDS,
    POSITIVE_WORDS,
    lexicon_size,
    polarity,
    score_items,
)
from alphaforge.providers.sentiment.news import (
    BloombergSource,
    MultiSourceNews,
    NewsItem,
    NewsSource,
    ReutersSource,
    WsjSource,
    make_source,
)

__all__ = [
    # news
    "NewsItem",
    "NewsSource",
    "ReutersSource",
    "BloombergSource",
    "WsjSource",
    "MultiSourceNews",
    "make_source",
    # lexicon
    "polarity",
    "score_items",
    "lexicon_size",
    "POSITIVE_WORDS",
    "NEGATIVE_WORDS",
    "MODEL_VERSION",
    # factors
    "attach_sentiment",
    "register_sentiment_factors",
    "daily_sentiment_frame",
    "neutralize_hint",
    "SENTIMENT_COLUMNS",
    "LOOKAHEAD_CAVEAT",
    # fear & greed
    "fear_greed_index",
    # digest
    "build_news_digest",
]
