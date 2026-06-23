"""A 股选池（自 mfa/data/universe.py 移植，回归验证保留）。

研究池 = 流动性过滤（trailing ADV 前 K）；可交易池过滤停牌 / 次新 / 封单。
当前缺 PIT 指数成分历史，故用近 N 日成交额前 K 近似研究池（mode=liquidity）。
步骤：剔除 ST（可配）→ 上市满 min_listed_days（以区间首日计）→ 流动性前 K。
PIT 安全：只用 lookback 段 trailing 流动性，不读未来。
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from alphaforge.market.spec import TradableUniverse


@dataclass(frozen=True)
class CnUniverseConfig:
    """选池参数（移植自 mfa.config.UniverseConfig）。"""

    mode: str = "liquidity"
    min_listed_days: int = 60
    exclude_st: bool = True
    top_liquidity_n: int = 800
    liquidity_lookback_days: int = 20


class CnUniverse(TradableUniverse):
    """A 股 ADV 流动性选池。"""

    def select(self, dates: list[str], ctx: dict | None = None) -> tuple[list[str], dict]:
        """返回 (universe_symbols, selection_info)。

        ctx['daily']：日线 [symbol, trade_date, amount]（可选）。
        ctx['stock_list']：标的清单 [symbol, is_st, list_date, delist_date]（可选）。
        ctx['config']：CnUniverseConfig（可选）。
        缺 daily 时透传 ctx['candidate_symbols']（默认空），info.mode = passthrough。
        """
        ctx = ctx or {}
        cfg = ctx.get("config") or CnUniverseConfig()
        daily = ctx.get("daily")
        ds = sorted(dates)
        start, end = ds[0], ds[-1]
        info: dict = {"mode": cfg.mode}

        if daily is None or len(daily) == 0:
            passthrough = list(ctx.get("candidate_symbols", []))
            info.update({"mode": "passthrough", "final_count": len(passthrough),
                         "note": "无 daily，直接透传候选符号"})
            return passthrough, info

        # 基础过滤：ST / 次新 / 退市（按 stock_list，避免幸存者 / 前视偏差，顾问 I-6）。
        candidates: set[str] | None = None
        sl = ctx.get("stock_list")
        if sl is not None and len(sl) > 0:
            pool = sl.copy()
            info["raw_count"] = int(len(pool))
            if cfg.exclude_st and "is_st" in pool.columns:
                pool = pool[~pool["is_st"].fillna(False)]
            if "list_date" in pool.columns:
                listed_cut = pd.Timestamp(start) - pd.Timedelta(days=cfg.min_listed_days)
                pool = pool[pool["list_date"].notna()
                            & (pd.to_datetime(pool["list_date"]) <= listed_cut)]
            if "delist_date" in pool.columns:
                dl = pd.to_datetime(pool["delist_date"])
                pool = pool[dl.isna() | (dl >= pd.Timestamp(end))]
            # 沪深分时仅含沪深（剔除北交所代码）。
            pool = pool[~pool["symbol"].astype(str).str.startswith(("4", "8", "92"))]
            candidates = set(pool["symbol"].astype(str))
            info["after_basic_filter"] = len(candidates)

        d = daily.copy()
        d["amount"] = pd.to_numeric(d.get("amount"), errors="coerce")
        d["symbol"] = d["symbol"].astype(str)
        if candidates is not None:
            d = d[d["symbol"].isin(candidates)]

        lookback = ds[: cfg.liquidity_lookback_days] or ds[:1]
        sub = d[d["trade_date"].isin(lookback)]
        if sub.empty:
            sub = d
        amt = sub.groupby("symbol")["amount"].mean()
        ranked = amt.sort_values(ascending=False)
        universe = ranked.head(cfg.top_liquidity_n).index.tolist()

        info["liquidity_filter_to"] = len(universe)
        info["final_count"] = len(universe)
        info["note"] = ("liquidity 近似研究池；缺 PIT 指数成分历史，"
                        "待接入成分快照后改 mode=index_member（DATA_GAP）")
        return sorted(universe), info
