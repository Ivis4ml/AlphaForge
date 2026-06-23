"""舆情情绪子系统测试（providers/sentiment）。

- lexicon.polarity：正面文本 > 0，负面文本 < 0。
- MultiSourceNews.fetch：返回的条目 .source 属于给定三源。
- fear_greed_index：value 落在 [0,100]，label 为字符串。
- register_sentiment_factors：向注册表新增 >= 4 个因子 id。
- 每个情绪 FactorSpec 的 source 或 mechanism 含模型回算 / model-recomputed 警示。
"""

from __future__ import annotations

from alphaforge.core.factors import build_default_registry
from alphaforge.providers.sentiment.factors import register_sentiment_factors
from alphaforge.providers.sentiment.fear_greed import fear_greed_index
from alphaforge.providers.sentiment.lexicon import polarity
from alphaforge.providers.sentiment.news import MultiSourceNews


def test_lexicon_polarity_signs():
    assert polarity("beats record strong growth") > 0
    assert polarity("plunge miss downgrade lawsuit") < 0


def test_multisource_news_sources():
    sources = ["reuters", "bloomberg", "wsj"]
    items = MultiSourceNews(sources, seed=1).fetch(["AAPL", "MSFT"], "2025-03-03", "2025-03-28")
    assert len(items) > 0
    for it in items:
        assert it.source in sources


def test_fear_greed_index_value_and_label(panel):
    fg = fear_greed_index(panel, "SPY")
    assert 0.0 <= fg["value"] <= 100.0
    assert isinstance(fg["label"], str)
    assert fg["label"]


def test_register_sentiment_factors_adds_ids():
    reg = build_default_registry()
    before = len(reg.ids())
    register_sentiment_factors(reg)
    after = len(reg.ids())
    assert after - before >= 4


def test_sentiment_factors_carry_recomputed_caveat():
    reg = build_default_registry()
    before_ids = set(reg.ids())
    register_sentiment_factors(reg)
    new_ids = [fid for fid in reg.ids() if fid not in before_ids]
    assert new_ids, "未注册任何新情绪因子"
    for fid in new_ids:
        spec = reg.spec(fid)
        text = f"{spec.source}\n{spec.mechanism}"
        assert ("模型回算" in text) or ("model-recomputed" in text), (
            f"情绪因子 {fid} 的 source/mechanism 缺少模型回算前视警示"
        )
