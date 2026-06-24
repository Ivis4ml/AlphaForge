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


def capture_trade_tape(
    panel: pd.DataFrame,
    factor_col: str,
    buy_time: str,
    sell_time: str,
    top_quantile: float,
    direction: int = 1,
    sell_postpone: bool = True,
    name_map: dict[str, str] | None = None,
    max_days: int = 40,
    max_positions: int = 12,
    max_blocked: int = 6,
    cost: CostModel | None = None,
    sell_date_map: dict[str, str] | None = None,
    sell_minute: str | None = None,
) -> dict:
    """逐日逐票还原"买入→持有→次日卖出"的真实交易序列，供前端做可交互动画。

    关键性质（对应 leader 意见"卖出 conditioned on 买入"）：
    - 只有在买点【可买】（buy_ok：未涨停封板）且因子有值的票才进入候选集合 elig；
      涨停封板的票根本不进篮子，因此也不会有卖出与收益——卖出严格依赖买入成立。
    - 卖点跌停封板（sell_ok=False）时按 sell_postpone 顺延到当日下一个可成交 bar；
      仍不可成交则记为 unfilled（无收益）。
    - 另外单列出"想买但因涨停被禁"的高分票，直观展示禁买如何改变可成交篮子。

    sell_date_map：买入交易日 -> 卖出交易日的结算锚点映射。None 时回落到 ``next_day_map``
        （A 股 T+1 次日映射），保数值口径不变；美股 T+0 由调用方传 ``same_day_map``。
    sell_minute：卖点分钟覆盖。None 时卖点用 ``sell_time``（A 股次日同点）；美股盘中/收盘
        退出由调用方传统一卖点分钟。
    """
    panel = panel.sort_values(["symbol", "trade_date", "minute_index"]).copy()
    panel["_sell_fill"] = _sell_postpone_price(panel)
    name_map = name_map or {}
    if sell_date_map is None:
        sell_date_map = next_day_map(sorted(panel["trade_date"].unique()))

    buy = panel.loc[panel["minute"].eq(buy_time), ["trade_date", "symbol", factor_col, "close_adj", "buy_ok"]].copy()
    buy = buy.rename(columns={"close_adj": "buy_close_adj"})
    buy["sell_date"] = buy["trade_date"].map(sell_date_map)
    buy = buy[buy["sell_date"].notna()]
    buy["score"] = buy[factor_col] * direction
    buy["buy_ok_b"] = buy["buy_ok"].fillna(False).astype(bool)
    buy["eligible_buy"] = buy["buy_ok_b"] & buy[factor_col].notna()
    # 在全体买点样本上排名，用于识别"想买但禁买"的高分票
    buy["rank_all"] = buy.groupby("trade_date")["score"].rank(pct=True, method="first")

    elig = buy[buy["eligible_buy"]].copy()
    elig["rank_pct"] = elig.groupby("trade_date")["score"].rank(pct=True, method="first")

    # 卖点分钟可被 sell_minute 覆盖：选取 (sell_minute or sell_time) 对应的卖出 bar。
    sell = panel.loc[panel["minute"].eq(sell_minute or sell_time)].rename(
        columns={"trade_date": "sell_date", "close_adj": "sell_close_at_t",
                 "sell_ok": "sell_ok_t", "_sell_fill": "sell_fill_t"}
    )[["sell_date", "symbol", "sell_close_at_t", "sell_ok_t", "sell_fill_t"]]
    merged = elig.merge(sell, on=["sell_date", "symbol"], how="left")
    sell_ok_b = merged["sell_ok_t"].fillna(False).astype(bool)
    postponed_price = merged["sell_fill_t"] if sell_postpone else np.nan
    merged["sell_eff"] = np.where(sell_ok_b, merged["sell_close_at_t"], postponed_price)
    merged["sell_status"] = np.where(
        sell_ok_b, "normal", np.where(pd.notna(merged["sell_eff"]), "postponed", "unfilled"))
    merged["ret"] = merged["sell_eff"] / merged["buy_close_adj"] - 1

    picked = merged[merged["rank_pct"] >= (1 - top_quantile)].copy()
    blocked = buy[(~buy["buy_ok_b"]) & buy[factor_col].notna() & (buy["rank_all"] >= (1 - top_quantile))]

    keep_dates = sorted(picked["trade_date"].unique())
    if len(keep_dates) > max_days:
        keep_dates = keep_dates[-max_days:]

    days_out: list[dict] = []
    for d in keep_dates:
        day_pick = picked[picked["trade_date"].eq(d)].sort_values("rank_pct", ascending=False)
        day_full = buy[buy["trade_date"].eq(d)]
        sold = day_pick[day_pick["ret"].notna()]
        positions = [{
            "symbol": r["symbol"], "name": name_map.get(r["symbol"], r["symbol"]),
            "rank_pct": round(float(r["rank_pct"]), 4),
            "buy_price": _f(r["buy_close_adj"]), "sell_price": _f(r["sell_eff"]),
            "ret": _f(r["ret"]), "sell_status": r["sell_status"],
        } for _, r in day_pick.head(max_positions).iterrows()]
        blk = blocked[blocked["trade_date"].eq(d)].sort_values("rank_all", ascending=False).head(max_blocked)
        blocked_examples = [{"symbol": r["symbol"], "name": name_map.get(r["symbol"], r["symbol"]),
                             "reason": "涨停封板，禁买"} for _, r in blk.iterrows()]
        days_out.append({
            "trade_date": d, "sell_date": sell_date_map.get(d),
            "n_universe": int(len(day_full)),
            "n_blocked_buy": int((~day_full["buy_ok_b"]).sum()),
            "n_picked": int(len(day_pick)),
            "n_sold": int(len(sold)),
            "n_postponed": int((day_pick["sell_status"] == "postponed").sum()),
            "n_unfilled": int((day_pick["sell_status"] == "unfilled").sum()),
            "portfolio_return": _f(sold["ret"].mean()) if len(sold) else None,
            "positions": positions,
            "blocked_buy_examples": blocked_examples,
        })

    rc = (cost or DEFAULT_COST).roundtrip
    rets = picked["ret"].dropna()
    net = rets - rc
    return {
        "factor": factor_col, "direction": int(direction),
        "buy_time": buy_time, "sell_time": sell_time, "top_quantile": top_quantile,
        "sell_postpone": sell_postpone, "n_days": len(days_out),
        "cost_bps": round(rc * 1e4, 2),
        "overall": {
            "mean_return": _f(rets.mean()) if len(rets) else None,
            "net_mean_return": _f(net.mean()) if len(rets) else None,
            "win_rate": _f((rets > 0).mean()) if len(rets) else None,
            "net_win_rate": _f((net > 0).mean()) if len(rets) else None,
            "avg_holdings": _f(picked.groupby("trade_date").size().mean()) if len(picked) else None,
            "total_trades": int(len(rets)),
        },
        "days": days_out,
    }


def heatmap_matrix(combo_summary: list[dict], top_quantile: float, value_key: str = "mean_return") -> dict:
    """把 combo_summary 透视成 6x6 热力图矩阵（买点×卖点）。"""
    sub = [r for r in combo_summary if r["top_quantile"] == top_quantile]
    buys = sorted({r["buy_time"] for r in sub})
    sells = sorted({r["sell_time"] for r in sub})
    lookup = {(r["buy_time"], r["sell_time"]): r.get(value_key) for r in sub}
    matrix = [[lookup.get((b, s)) for s in sells] for b in buys]
    return {"buy_times": buys, "sell_times": sells, "matrix": matrix, "value_key": value_key, "top_quantile": top_quantile}
