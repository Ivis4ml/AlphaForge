"""市场适配层测试（us_equity / cn_ashare 的 MarketSpec 协议族）。

- 可交易性：良性合成分钟帧 -> is_tradable.mean() > 0.9。
- 符号归一：美股大写去后缀；A 股补零取 6 位。
- 公司行动：美股 split 后复权，最新日 adj_factor == 1.0。
- 标量属性：美股 supports_short / has_intraday_close True、supports_sell_postpone False；A 股相反。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from alphaforge.market import get_market


def _benign_minute_frame(n: int = 240, seed: int = 0) -> pd.DataFrame:
    """构造一只标的、一交易日的良性合成分钟帧（无封停、有量、价格平稳）。"""
    rng = np.random.default_rng(seed)
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.05, n))
    minutes = [f"{9 + (i + 1) // 60:02d}:{(i + 1) % 60:02d}" for i in range(n)]
    return pd.DataFrame(
        {
            "symbol": ["AAPL"] * n,
            "trade_date": ["2025-03-03"] * n,
            "minute": minutes,
            "close": close,
            "high": close + 0.03,
            "low": close - 0.03,
            "volume": np.full(n, 1_000.0),
            "amount": close * 1_000.0,
        }
    )


def test_us_tradability_attach_flags_benign():
    us = get_market("us_equity")
    frame = _benign_minute_frame()
    out = us.tradability.attach_flags(frame.copy())
    assert "is_tradable" in out.columns
    assert out["is_tradable"].mean() > 0.9


def test_us_normalize_symbol():
    us = get_market("us_equity")
    assert us.normalize_symbol("aapl.us") == "AAPL"
    assert us.normalize_symbol("AAPL:NASDAQ") == "AAPL"
    assert us.normalize_symbol("ibm.n") == "IBM"
    # 类别股 / SPAC 单位 / 权证的 "." 后缀是标的原生标识，必须保留。
    assert us.normalize_symbol("brk.a") == "BRK.A"
    assert us.normalize_symbol("BRK.B") == "BRK.B"
    assert us.normalize_symbol("AAC.U") == "AAC.U"
    assert us.normalize_symbol("achr.ws") == "ACHR.WS"
    assert us.normalize_symbol("BAC.PR.A") == "BAC.PR.A"


def test_cn_normalize_symbol():
    cn = get_market("cn_ashare")
    assert cn.normalize_symbol("sh600000") == "600000"


def test_us_split_corp_action_latest_factor_is_one():
    us = get_market("us_equity")
    daily = pd.DataFrame(
        {
            "symbol": ["AAPL"] * 4,
            "trade_date": ["2025-03-03", "2025-03-04", "2025-03-05", "2025-03-06"],
            "close": [100.0, 102.0, 50.0, 51.0],
        }
    )
    actions = pd.DataFrame(
        {
            "symbol": ["AAPL"],
            "ex_date": ["2025-03-05"],
            "split_ratio": [2.0],
            "cash_div": [0.0],
        }
    )
    adj = us.corporate_action.adjust(daily, actions)
    latest = adj.sort_values("trade_date").iloc[-1]
    # back-adjust：最新日因子固定为 1.0，历史日向上回算（2.0）。
    assert latest["adj_factor"] == 1.0


def test_us_scalar_attributes():
    us = get_market("us_equity")
    assert us.supports_short is True
    assert us.has_intraday_close is True
    assert us.supports_sell_postpone is False


def test_cn_scalar_attributes_are_opposite():
    cn = get_market("cn_ashare")
    assert cn.supports_short is False
    assert cn.has_intraday_close is False
    assert cn.supports_sell_postpone is True
