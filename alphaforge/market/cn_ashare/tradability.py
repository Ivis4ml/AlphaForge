"""A 股可交易性：涨跌停价 + 封板归约到 buy_ok/sell_ok/is_tradable（自 mfa/data/limit.py 移植）。

口径（汇报执行方案 §2.2/§2.3）：
- 涨跌停价 = 不复权上一交易日收盘 × (1 ± 比例)，Decimal + ROUND_HALF_UP 到 0.01。
- 封板：某分钟 high == low == 涨跌停价（一字 / 封死）视为不可成交。
- 买点涨停封板剔除；卖点跌停封板顺延（顺延在回测层处理）。
- halt_reason = limit_seal（封板）/ zero_volume / ""。

market-specific 的 Decimal 限价工具（limit_prices / limit_ratio_for）内联于此（不依赖 mfa）。
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import numpy as np
import pandas as pd

from alphaforge.market.spec import TradabilityModel

from alphaforge.market.cn_ashare.constants import DEFAULT_LIMIT_RATIOS, board_of

_PRICE_EPS = 0.005  # 价格比较容差（< 半分钱）


def limit_ratio_for(symbol: str, is_st: bool, ratios: dict[str, str]) -> Decimal:
    """返回该股票的涨跌停比例（Decimal）。ST 优先（汇报执行方案 §2.2）。"""
    if is_st:
        return Decimal(ratios.get("st", "0.05"))
    return Decimal(ratios.get(board_of(symbol), "0.10"))


def limit_prices(prev_close_raw: float, ratio: Decimal) -> tuple[float, float]:
    """涨跌停价：不复权前收盘 × (1 ± 比例)，严格四舍五入到 0.01。

    必须用 Decimal + ROUND_HALF_UP；Python 内置 round() 为银行家舍入会算错
    （汇报执行方案 §2.2）。
    """
    base = Decimal(str(prev_close_raw))
    q = Decimal("0.01")
    up = (base * (Decimal(1) + ratio)).quantize(q, rounding=ROUND_HALF_UP)
    dn = (base * (Decimal(1) - ratio)).quantize(q, rounding=ROUND_HALF_UP)
    return float(up), float(dn)


def compute_daily_limits(daily_prev: pd.DataFrame, st_map: dict[str, bool],
                         ratios: dict[str, str]) -> pd.DataFrame:
    """对每个 (symbol, trade_date) 由 prev_close_raw 算涨跌停价。

    daily_prev: 含 symbol, trade_date, prev_close_raw。
    返回 symbol, trade_date, limit_up, limit_down。
    """
    df = daily_prev.dropna(subset=["prev_close_raw"]).copy()
    ups: list[float] = []
    dns: list[float] = []
    for row in df.itertuples(index=False):
        ratio = limit_ratio_for(row.symbol, st_map.get(row.symbol, False), ratios)
        up, dn = limit_prices(row.prev_close_raw, ratio)
        ups.append(up)
        dns.append(dn)
    df["limit_up"] = ups
    df["limit_down"] = dns
    return df[["symbol", "trade_date", "limit_up", "limit_down"]]


class CnTradability(TradabilityModel):
    """A 股涨跌停封板可交易性模型。"""

    def attach_flags(self, panel: pd.DataFrame, ctx: dict | None = None) -> pd.DataFrame:
        """在分钟面板上打可成交性标签。

        ctx 可携带：
            st_map: {symbol: bool} ST 标记（默认空 = 全非 ST）。
            ratios: 涨跌停比例 dict（默认 DEFAULT_LIMIT_RATIOS）。
        若面板已含 limit_up/limit_down 则直接用；否则由 prev_close_raw + st_map + ratios 计算。
        """
        ctx = ctx or {}
        st_map = ctx.get("st_map") or {}
        ratios = ctx.get("ratios") or DEFAULT_LIMIT_RATIOS
        p = panel

        # 缺 limit_up/down 时，用 prev_close_raw 现算（每行按板块 / ST 取比例）。
        if ("limit_up" not in p.columns or "limit_down" not in p.columns) and "prev_close_raw" in p.columns:
            limits = compute_daily_limits(
                p[["symbol", "trade_date", "prev_close_raw"]].drop_duplicates(),
                st_map, ratios,
            )
            p = p.merge(limits, on=["symbol", "trade_date"], how="left")

        if "limit_up" not in p.columns:
            p["limit_up"] = np.nan
        if "limit_down" not in p.columns:
            p["limit_down"] = np.nan

        high, low, close = p["high"], p["low"], p["close"]
        lu, ld = p["limit_up"], p["limit_down"]

        p["is_zero_volume"] = (p["volume"].fillna(0) <= 0)
        # 触及涨跌停（最高 / 最低达到限价）
        p["is_limit_up"] = lu.notna() & (high >= lu - _PRICE_EPS)
        p["is_limit_down"] = ld.notna() & (low <= ld + _PRICE_EPS)
        # 封板：一字 / 封死（high==low 且贴近限价）
        one_word = (high - low).abs() <= _PRICE_EPS
        is_sealed_up = lu.notna() & one_word & (np.abs(close - lu) <= _PRICE_EPS)
        is_sealed_down = ld.notna() & one_word & (np.abs(close - ld) <= _PRICE_EPS)
        # 可成交：有量、价格有效。买 / 卖分别受涨停 / 跌停封板约束（涨停禁买、跌停禁卖，§2.3）。
        valid = close.notna() & (close > 0) & ~p["is_zero_volume"]
        p["buy_ok"] = valid & ~is_sealed_up      # 涨停封板禁买
        p["sell_ok"] = valid & ~is_sealed_down    # 跌停封板禁卖
        p["is_tradable"] = valid & ~is_sealed_up & ~is_sealed_down

        # 泛化契约列：封板归约到 halt_flag + halt_reason。
        sealed = is_sealed_up | is_sealed_down
        p["halt_flag"] = sealed
        p["halt_reason"] = np.where(
            sealed, "limit_seal",
            np.where(p["is_zero_volume"].to_numpy(), "zero_volume", ""),
        )
        return p
