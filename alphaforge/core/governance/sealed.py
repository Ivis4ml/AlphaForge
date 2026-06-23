"""封闭评估协议（参考 LBG-Agent：sealed test 仅开一次，LLM 永不接触）。

按时间顺序把可用交易日切成 train / validation / sealed-test 三段。发现循环只看
train+validation 的 IC；sealed 段在所有试验结束后开启一次，对已接受卡片各评估一次。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from alphaforge.core.backtest.metrics import ic_series, ic_summary
from alphaforge.core.settlement import next_day_map


def _forward_ret_frame(panel: pd.DataFrame, buy_time: str, sell_time: str,
                       sell_date_map: dict[str, str] | None = None,
                       sell_minute: str | None = None) -> pd.DataFrame:
    """构造 (trade_date, symbol, fwd_ret) 前向收益（次日同向时点，复权价）。

    结算锚点泛化：``sell_date_map``（买入交易日 -> 卖出交易日）默认回落到 ``next_day_map``
    以保 A 股 T+1 口径不变；``sell_minute`` 覆盖卖点分钟，None 时沿用 ``sell_time``。
    """
    panel = panel.sort_values(["symbol", "trade_date", "minute_index"])
    if sell_date_map is None:
        sell_date_map = next_day_map(sorted(panel["trade_date"].unique()))
    buy = panel.loc[panel["minute"].eq(buy_time), ["trade_date", "symbol", "close_adj", "buy_ok"]].copy()
    buy["sell_date"] = buy["trade_date"].map(sell_date_map)
    sell = panel.loc[panel["minute"].eq(sell_minute or sell_time), ["trade_date", "symbol", "close_adj", "sell_ok"]].rename(
        columns={"trade_date": "sell_date", "close_adj": "sell_close"}
    )
    m = buy.merge(sell, on=["sell_date", "symbol"], how="left")
    m["fwd_ret"] = np.where(m["sell_ok"].fillna(False), m["sell_close"] / m["close_adj"] - 1, np.nan)
    return m[["trade_date", "symbol", "fwd_ret", "buy_ok"]]


def _ic_from_fwd(panel: pd.DataFrame, factor_col: str, fwd: pd.DataFrame, buy_time: str) -> dict:
    """给定【预计算的前向收益帧 fwd】，按统一口径算单因子 IC 摘要（供 walk_forward 下推复用）。

    口径与 evaluate_factor_ic 完全一致：取买点截面因子值、(date,symbol) 去重、buy_ok 过滤、RankIC。
    fwd 必须含列 trade_date/symbol/fwd_ret/buy_ok。把"前向收益计算"与"按因子算 IC"解耦，
    使 walk_forward 各折共用一份候选无关的前向帧，避免逐折逐候选重算（性能优化，不改数值）。
    """
    fbuy = panel.loc[panel["minute"].eq(buy_time), ["trade_date", "symbol", factor_col]].drop_duplicates(["trade_date", "symbol"])
    df = fbuy.merge(fwd, on=["trade_date", "symbol"], how="inner")
    df = df[df["buy_ok"].fillna(False)].rename(columns={factor_col: "f", "fwd_ret": "r"})
    return ic_summary(ic_series(df, "f", "r"))


def evaluate_factor_ic(panel: pd.DataFrame, factor_col: str, buy_time: str = "10:00", sell_time: str = "14:45",
                       sell_date_map: dict[str, str] | None = None, sell_minute: str | None = None) -> dict:
    """单因子在代表性组合上的 IC 摘要（用于搜寻打分，比 36 组合快）。

    仅在【买点可买】(buy_ok) 票上计 IC，与 36 组合 / 显著性回归口径一致：涨停封板禁买的票
    不可建仓，其因子-收益关系不应计入信号评价。buy_ok 在买点已知，非未来函数（审查 no_lookahead 统一口径）。
    """
    fwd = _forward_ret_frame(panel, buy_time, sell_time, sell_date_map=sell_date_map, sell_minute=sell_minute)
    # 取买点截面的因子值；按 (date, symbol) 去重，防止同一股票日重复计入 IC（审查发现修复）
    return _ic_from_fwd(panel, factor_col, fwd, buy_time)


@dataclass(frozen=True)
class Windows:
    train: tuple[str, str]
    val: tuple[str, str]
    sealed: tuple[str, str]

    def as_dict(self) -> dict:
        return {"train": list(self.train), "val": list(self.val), "sealed": list(self.sealed)}


def split_windows(panel: pd.DataFrame, train_frac: float = 0.6, val_frac: float = 0.2) -> Windows:
    """按交易日顺序三分。sealed 段为最后 (1-train-val)。"""
    dates = sorted(panel["trade_date"].unique())
    n = len(dates)
    i_tr = max(1, int(n * train_frac))
    i_va = max(i_tr + 1, int(n * (train_frac + val_frac)))
    i_va = min(i_va, n - 1)
    return Windows(
        train=(dates[0], dates[i_tr - 1]),
        val=(dates[i_tr], dates[i_va - 1]),
        sealed=(dates[i_va], dates[-1]),
    )


def slice_panel(panel: pd.DataFrame, window: tuple[str, str]) -> pd.DataFrame:
    lo, hi = window
    return panel[(panel["trade_date"] >= lo) & (panel["trade_date"] <= hi)]


def window_ic(panel: pd.DataFrame, col: str, window: tuple[str, str], buy_time: str, sell_time: str,
              sell_date_map: dict[str, str] | None = None, sell_minute: str | None = None) -> float | None:
    sub = slice_panel(panel, window)
    if sub.empty:
        return None
    return evaluate_factor_ic(sub, col, buy_time, sell_time,
                              sell_date_map=sell_date_map, sell_minute=sell_minute)["rank_ic"]
