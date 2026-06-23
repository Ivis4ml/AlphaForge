"""动态卖出条件 / ExitScore（技术规格 §23；实验二）。

替代固定时点卖出：买入后于次日 (T+1) 盘中按规则在第一个触发条件处卖出。
规则（参数须事先固定，不据回测结果调参）：
- 止盈 take_profit：累计收益 >= tp。
- 止损 stop_loss：累计收益 <= sl。
- 时间止盈/止损 max_hold：到 max_hold_time 仍未触发则卖出。
- 卖点须 sell_ok（跌停封板顺延至当日后第一个可卖 bar）。

结算锚点泛化（migration.html §07）：A 股隐式 T+1 的 ``next_map`` 被外置为可注入的
``sell_date_map``（买入交易日 -> 卖出交易日），默认回落到 ``next_day_map`` 以保 A 股口径不变；
美股 T+0 由调用方传 ``same_day_map``（买卖同日盘中按规则退出）。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from alphaforge.core.backtest.metrics import portfolio_summary
from alphaforge.core.settlement import next_day_map


@dataclass(frozen=True)
class ExitParams:
    take_profit: float = 0.03
    stop_loss: float = -0.03
    max_hold_time: str = "14:45"   # 次日最晚卖出时点
    label: str = "tp3_sl3_t1445"


def _pick_positions(panel: pd.DataFrame, factor_col: str, buy_time: str, q: float, direction: int, sell_date_map: dict) -> pd.DataFrame:
    buy = panel.loc[panel["minute"].eq(buy_time), ["trade_date", "symbol", factor_col, "close_adj", "buy_ok"]].copy()
    buy = buy.rename(columns={"close_adj": "buy_close_adj"})
    buy["sell_date"] = buy["trade_date"].map(sell_date_map)
    buy = buy[buy["sell_date"].notna() & buy["buy_ok"].fillna(False) & buy[factor_col].notna()]
    buy["score"] = buy[factor_col] * direction
    buy["rank_pct"] = buy.groupby("trade_date")["score"].rank(pct=True, method="first")
    return buy[buy["rank_pct"] >= (1 - q)].copy()


def dynamic_exit_returns(panel: pd.DataFrame, picks: pd.DataFrame, params: ExitParams) -> pd.DataFrame:
    """对每个持仓在次日盘中按 ExitParams 求卖出收益。"""
    if picks.empty:
        return pd.DataFrame()
    picks = picks.reset_index(drop=True)
    picks["pos_id"] = picks.index
    nextbars = panel[["trade_date", "symbol", "minute", "minute_index", "close_adj", "sell_ok"]].rename(
        columns={"trade_date": "sell_date", "close_adj": "bar_close_adj"}
    )
    m = picks[["pos_id", "sell_date", "symbol", "buy_close_adj"]].merge(nextbars, on=["sell_date", "symbol"], how="left")
    m = m.sort_values(["pos_id", "minute_index"])
    m["cum_ret"] = m["bar_close_adj"] / m["buy_close_adj"] - 1
    m["is_sellable"] = m["sell_ok"].fillna(False)
    trig_tp = m["cum_ret"] >= params.take_profit
    trig_sl = m["cum_ret"] <= params.stop_loss
    trig_time = m["minute"] >= params.max_hold_time
    m["triggered"] = (trig_tp | trig_sl | trig_time) & m["is_sellable"]
    m["rule"] = np.select(
        [trig_tp & m["is_sellable"], trig_sl & m["is_sellable"], trig_time & m["is_sellable"]],
        ["take_profit", "stop_loss", "time_stop"], default="hold",
    )

    out = []
    for pos_id, g in m.groupby("pos_id", sort=False):
        trg = g[g["triggered"]]
        if not trg.empty:
            row = trg.iloc[0]
        else:
            sellable = g[g["is_sellable"]]
            if sellable.empty:
                continue
            row = sellable.iloc[-1]
            row = row.copy()
            row["rule"] = "eod"
        out.append({"pos_id": pos_id, "ret": row["cum_ret"], "rule": row["rule"], "exit_minute": row["minute"]})
    res = pd.DataFrame(out)
    return picks.merge(res, on="pos_id", how="inner")


def run_dynamic_exit(
    panel: pd.DataFrame, factor_col: str, buy_times: list[str], top_quantiles: list[float],
    direction: int, params: ExitParams,
    sell_date_map: dict[str, str] | None = None,
) -> list[dict]:
    """对各买点 × top-k 用动态退出汇总收益（实验二）。

    sell_date_map：买入交易日 -> 卖出交易日的结算锚点映射。None 时回落到 ``next_day_map``
        （A 股 T+1 次日映射），保数值口径不变；美股 T+0 由调用方传 ``same_day_map``。
    """
    panel = panel.sort_values(["symbol", "trade_date", "minute_index"])
    if sell_date_map is None:
        sell_date_map = next_day_map(sorted(panel["trade_date"].unique()))
    summaries = []
    for bt in buy_times:
        for q in top_quantiles:
            picks = _pick_positions(panel, factor_col, bt, q, direction, sell_date_map)
            res = dynamic_exit_returns(panel, picks, params)
            if res.empty:
                continue
            daily = res.groupby("trade_date")["ret"].mean()
            ps = portfolio_summary(daily)
            rule_mix = res["rule"].value_counts(normalize=True).round(4).to_dict()
            ps.update({"factor": factor_col, "buy_time": bt, "top_quantile": q,
                       "exit": params.label, "rule_mix": rule_mix})
            summaries.append(ps)
    return summaries
