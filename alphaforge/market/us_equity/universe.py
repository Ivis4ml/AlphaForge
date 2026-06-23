"""美股选池（migration.html §09.1）。

研究池 = 流动性过滤（trailing ADV 前 K）+ 低价剔除（< min_price）+ 风险剔除。
真实生产应接 LISTING_STATUS 逐日成分史（survivorship-free），即逐日成分而非区间末快照；
此处给出 ADV 近似实现，缺逐日成分史的部分见 docstring 与 info 标注。

survivorship-free 说明：本实现仅用 lookback 段 trailing 流动性，不读未来；但 candidate
集合若来自"当前仍存续"清单会引入幸存者偏差。接入逐日 LISTING_STATUS 缓存后，candidate
应按区间内真实存在（list_date <= start，delist_date >= end）框定。
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from alphaforge.market.spec import TradableUniverse


@dataclass(frozen=True)
class UsUniverseConfig:
    """选池参数。"""

    min_price: float = 5.0
    top_liquidity_n: int = 500
    liquidity_lookback_days: int = 20
    min_listed_days: int = 60
    exclude_risk: bool = True


class UsUniverse(TradableUniverse):
    """美股 ADV 流动性选池。"""

    def select(self, dates: list[str], ctx: dict | None = None) -> tuple[list[str], dict]:
        """返回 (universe_symbols, selection_info)。

        ctx['daily']：日线 [symbol, trade_date, close, amount]（可选）。
        ctx['config']：UsUniverseConfig（可选，默认见上）。
        缺 daily 时透传 ctx['candidate_symbols']（默认空），info.mode = passthrough。
        """
        ctx = ctx or {}
        cfg = ctx.get("config") or UsUniverseConfig()
        daily = ctx.get("daily")

        if daily is None or len(daily) == 0:
            passthrough = list(ctx.get("candidate_symbols", []))
            return passthrough, {"mode": "passthrough", "final_count": len(passthrough),
                                 "note": "无 daily，直接透传候选符号"}

        d = daily.copy()
        d["close"] = pd.to_numeric(d.get("close"), errors="coerce")
        d["amount"] = pd.to_numeric(d.get("amount"), errors="coerce")
        ds = sorted(dates)
        lookback = ds[: cfg.liquidity_lookback_days] or ds[:1]
        info: dict = {"mode": "liquidity_adv", "lookback_days": len(lookback),
                      "lookback_first": lookback[0], "lookback_last": lookback[-1]}

        # 仅用 lookback 段（trailing，PIT 安全）。
        sub = d[d["trade_date"].isin(lookback)]
        if sub.empty:
            sub = d
        info["raw_symbols"] = int(d["symbol"].nunique())

        # 低价剔除：lookback 段末日（或均值）收盘 < min_price 视为低价股。
        last_close = (sub.sort_values("trade_date").groupby("symbol")["close"].last())
        low_price = last_close[last_close < cfg.min_price].index
        info["low_price_drop"] = int(len(low_price))

        # 风险剔除（ctx['risk_symbols']：破产 / 退市风险等，bool 或 set）。
        risk_symbols: set[str] = set()
        if cfg.exclude_risk:
            risk_symbols = set(ctx.get("risk_symbols", []) or [])
        info["risk_drop"] = int(len(risk_symbols))

        adv = sub.groupby("symbol")["amount"].mean()
        excluded = set(low_price) | risk_symbols
        adv = adv.drop(labels=[s for s in excluded if s in adv.index], errors="ignore")
        ranked = adv.sort_values(ascending=False)
        universe = ranked.head(cfg.top_liquidity_n).index.tolist()

        info["after_filter"] = int(len(adv))
        info["final_count"] = len(universe)
        info["note"] = ("ADV 近似研究池；缺 PIT 逐日成分史（LISTING_STATUS），"
                        "survivorship-free 待接入逐日成分快照（DATA_GAP）")
        return sorted(universe), info
