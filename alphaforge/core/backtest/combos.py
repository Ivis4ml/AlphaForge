"""固定买卖时点 6x6=36 组合回测（汇报执行方案 §2.1/§2.3）。

- 买点取该 bar 收盘价；卖点为次一交易日同一时点收盘价；ret = sell_close_adj/buy_close_adj-1。
- 收益用复权价，涨跌停判定用不复权价。
- 买点涨停封板剔除（统计剔除率）；卖点跌停封板顺延至当日后第一个可成交 bar（sell_postpone）。
- 方向用因子经济先验 default_direction，避免用同期 IC 符号造成方向过拟合；IC 单独按原始因子计算。

结算锚点泛化（migration.html §07）：A 股隐式 T+1 的 ``next_map`` 被外置为可注入的
``sell_date_map``（买入交易日 -> 卖出交易日），默认回落到 ``next_day_map`` 以保 A 股口径不变；
卖点分钟可由 ``sell_minute`` 覆盖（美股盘中/收盘退出），缺省沿用各 ``sell_time``（A 股次日同点）。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from alphaforge.core.backtest.cost import DEFAULT_COST, CostModel
from alphaforge.core.backtest.metrics import _f, ic_series, ic_summary, net_portfolio_summary, portfolio_summary
from alphaforge.core.settlement import next_day_map


def _sell_postpone_price(panel: pd.DataFrame) -> pd.Series:
    """每个 bar 起、当日内第一个可卖(sell_ok) bar 的复权收盘价（bfill within symbol+date）。"""
    fillable = panel["close_adj"].where(panel["sell_ok"])
    return fillable.groupby([panel["symbol"], panel["trade_date"]], sort=False).bfill()


def run_36_combo(
    panel: pd.DataFrame,
    factor_col: str,
    buy_times: list[str],
    sell_times: list[str],
    top_quantiles: list[float],
    direction: int = 1,
    sell_postpone: bool = True,
    cost: CostModel | None = None,
    sell_date_map: dict[str, str] | None = None,
    sell_minute: str | None = None,
) -> dict:
    """返回 dict：combo_summary / ic_table / ic_timeseries / blocked stats。

    combo_summary 同时给出毛收益与扣成本净收益（顾问 I-1）；日度完整往返 turnover=1.0。

    sell_date_map：买入交易日 -> 卖出交易日的结算锚点映射。None 时回落到 ``next_day_map``
        （A 股 T+1 次日映射），保数值口径不变；美股 T+0 由调用方传 ``same_day_map``。
    sell_minute：卖点分钟覆盖。None 时各卖点用各自 ``sell_time``（A 股次日同点）；美股盘中/
        收盘退出由调用方传统一卖点分钟。
    """
    cost = cost or DEFAULT_COST
    rc = cost.roundtrip
    panel = panel.sort_values(["symbol", "trade_date", "minute_index"]).copy()
    panel["_sell_fill"] = _sell_postpone_price(panel)

    if sell_date_map is None:
        sell_date_map = next_day_map(sorted(panel["trade_date"].unique()))

    combo_summary: list[dict] = []
    ic_table: list[dict] = []
    ic_timeseries: dict[str, list] = {}

    # 卖点分钟可被 sell_minute 覆盖：每个 sell_time 实际选取 (sell_minute or st) 对应的卖出 bar。
    sell_idx = {t: panel.loc[panel["minute"].eq(sell_minute or t)] for t in set(sell_times)}

    for bt in buy_times:
        buy = panel.loc[panel["minute"].eq(bt), ["trade_date", "symbol", factor_col, "close_adj", "buy_ok"]].copy()
        buy = buy.rename(columns={"close_adj": "buy_close_adj"})
        buy["sell_date"] = buy["trade_date"].map(sell_date_map)
        buy = buy[buy["sell_date"].notna()]
        buy["score"] = buy[factor_col] * direction
        buy["eligible_buy"] = buy["buy_ok"].fillna(False) & buy[factor_col].notna()
        # 仅在合格集合内做横截面分位
        elig = buy[buy["eligible_buy"]].copy()
        elig["rank_pct"] = elig.groupby("trade_date")["score"].rank(pct=True, method="first")

        for st in sell_times:
            sell = sell_idx[st].rename(
                columns={"trade_date": "sell_date", "close_adj": "sell_close_at_t", "sell_ok": "sell_ok_t", "_sell_fill": "sell_fill_t"}
            )[["sell_date", "symbol", "sell_close_at_t", "sell_ok_t", "sell_fill_t"]]
            merged = elig.merge(sell, on=["sell_date", "symbol"], how="left")

            # merge 引入 NaN 后 sell_ok_t 变 object dtype，必须 astype(bool) 再取反，否则 ~ 是按位取反得整数
            sell_ok_b = merged["sell_ok_t"].fillna(False).astype(bool)
            postponed = merged["sell_fill_t"] if sell_postpone else np.nan
            merged["sell_eff"] = np.where(sell_ok_b, merged["sell_close_at_t"], postponed)
            merged["blocked_sell"] = ~sell_ok_b
            merged["ret"] = merged["sell_eff"] / merged["buy_close_adj"] - 1

            # IC：原始因子 vs 前向收益（不分位、不施方向），逐日
            ic_in = merged[["trade_date", factor_col, "ret"]].rename(columns={factor_col: "f", "ret": "r"})
            ic_df = ic_series(ic_in, "f", "r")
            summ = ic_summary(ic_df)
            summ.update({"buy_time": bt, "sell_time": st})
            ic_table.append(summ)
            ic_timeseries[f"{bt}->{st}"] = ic_df.to_dict("records")

            # 涨停买入剔除率（相对全体买点样本）
            full_buy = buy[buy["trade_date"].notna()]
            blocked_buy_rate = float((~full_buy["buy_ok"].fillna(False).astype(bool)).mean()) if len(full_buy) else np.nan

            for q in top_quantiles:
                picked = merged[merged["rank_pct"] >= (1 - q)].copy()
                valid = picked[picked["ret"].notna()]
                daily = valid.groupby("trade_date")["ret"].mean()
                ps = portfolio_summary(daily)
                ps.update(net_portfolio_summary(daily, rc, turnover=1.0))
                ps.update(
                    {
                        "factor": factor_col,
                        "buy_time": bt,
                        "sell_time": st,
                        "top_quantile": q,
                        "direction": direction,
                        "avg_holdings": float(valid.groupby("trade_date").size().mean()) if len(valid) else 0.0,
                        "blocked_buy_rate": round(blocked_buy_rate, 6) if not np.isnan(blocked_buy_rate) else None,
                        "blocked_sell_rate": round(float(picked["blocked_sell"].mean()), 6) if len(picked) else None,
                        "unfilled_rate": round(float(picked["ret"].isna().mean()), 6) if len(picked) else None,
                    }
                )
                combo_summary.append(ps)

    return {
        "factor": factor_col,
        "buy_times": list(buy_times),
        "sell_times": list(sell_times),
        "top_quantiles": list(top_quantiles),
        "direction": direction,
        "cost": cost.as_dict(),
        "combo_summary": combo_summary,
        "ic_table": ic_table,
        "ic_timeseries": ic_timeseries,
    }
