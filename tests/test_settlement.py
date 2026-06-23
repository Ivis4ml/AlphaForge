"""结算锚点契约测试（core/settlement + market calendar + backtest 默认路径）。

- next_day_map：每个交易日映射到下一交易日，丢弃最后一日。
- same_day_map：恒等映射。
- 美股 settlement_anchor：T+0 当日映射（mode=intraday_close）。
- A 股 settlement_anchor：T+1 次日映射。
- backtest.build_portfolio 默认路径（不传 sell_date_map）= 次日结算（n_days = n_dates - 1）；
  显式 same_day_map 保留全部日（n_days = n_dates）。
"""

from __future__ import annotations

from alphaforge.core.settlement import SettlementPlan, next_day_map, same_day_map
from alphaforge.market import get_market


def test_next_day_map_drops_last():
    dates = ["2025-03-03", "2025-03-04", "2025-03-05"]
    nm = next_day_map(dates)
    assert nm == {"2025-03-03": "2025-03-04", "2025-03-04": "2025-03-05"}
    # 最后一日无次日，被丢弃。
    assert "2025-03-05" not in nm
    assert len(nm) == len(dates) - 1


def test_same_day_map_is_identity():
    dates = ["2025-03-03", "2025-03-04", "2025-03-05"]
    sm = same_day_map(dates)
    assert sm == {d: d for d in dates}
    assert all(sm[d] == d for d in dates)


def test_us_settlement_anchor_is_same_day_intraday_close():
    dates = ["2025-03-03", "2025-03-04", "2025-03-05"]
    us = get_market("us_equity")
    plan = us.calendar.settlement_anchor(dates, "09:35", "15:55")
    assert isinstance(plan, SettlementPlan)
    # T+0：买入日映射到自身。
    assert plan.sell_date_map == same_day_map(dates)
    # 15:55 早于收盘 16:00，模式记为 intraday_close。
    assert plan.mode == "intraday_close"
    assert plan.sell_minute == "15:55"


def test_cn_settlement_anchor_is_next_day():
    dates = ["2025-03-03", "2025-03-04", "2025-03-05"]
    cn = get_market("cn_ashare")
    plan = cn.calendar.settlement_anchor(dates, "09:35", "15:55")
    assert isinstance(plan, SettlementPlan)
    # T+1：买入日映射到次日。
    assert plan.sell_date_map == next_day_map(dates)
    assert plan.sell_date_map["2025-03-03"] == "2025-03-04"


def test_build_portfolio_default_is_next_day(panel):
    from alphaforge.core.backtest.portfolio import build_portfolio
    from alphaforge.core.factors import compute_factor_matrix, default_registry

    reg = default_registry()
    fm, _ = compute_factor_matrix(panel, reg)
    factor_col = reg.ids()[0]
    n_dates = panel["trade_date"].nunique()

    # 默认路径：不传 sell_date_map -> 内部用 next_day_map -> 丢弃最后一日。
    out_default = build_portfolio(fm, factor_col, "09:35", "15:55", top_quantile=0.10, scheme="rank")
    assert out_default["n_days"] == n_dates - 1

    # 显式 same_day_map：保留全部交易日。
    sdm = same_day_map(sorted(panel["trade_date"].unique()))
    out_same = build_portfolio(
        fm, factor_col, "09:35", "15:55", top_quantile=0.10, scheme="rank",
        sell_date_map=sdm, sell_minute="15:55",
    )
    assert out_same["n_days"] == n_dates
