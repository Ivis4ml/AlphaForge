"""A 股公司行动：后复权比值 adj_factor = close_hfq / close_raw（回归验证保留）。

口径：
- A 股复权用供应商提供的后复权收盘（close_hfq）；adj_factor = close_hfq / close_raw。
- prev_close_raw = 同 symbol 前一交易日未复权收盘（shift 1）；为涨跌停 / 限价基准。
- 缺后复权数据时 adj_factor = 1.0 并标 DATA_GAP。

返回 [symbol, trade_date, adj_factor, prev_close_raw]；版本 / 缺口信息挂在 ``.attrs['meta']``。
"""

from __future__ import annotations

import pandas as pd

from alphaforge.market.spec import CorporateActionModel


class CnCorporateAction(CorporateActionModel):
    """A 股后复权比值模型。"""

    def adjust(self, daily: pd.DataFrame, actions: pd.DataFrame | None = None,
               actions_version: str = "none") -> pd.DataFrame:
        """计算每 (symbol, trade_date) 的后复权因子与前收盘。

        Args:
            daily: 未复权日线 [symbol, trade_date, ..., close]。
            actions: 后复权收盘 [symbol, trade_date, close_hfq]（A 股口径，提供则用其比值）；
                     None 退化为 adj_factor=1.0。
            actions_version: 复权数据版本号（写入 meta）。
        """
        d = daily[[c for c in ("symbol", "trade_date", "close") if c in daily.columns]].copy()
        d["close"] = pd.to_numeric(d["close"], errors="coerce")
        d = d.sort_values(["symbol", "trade_date"]).reset_index(drop=True)
        d["prev_close_raw"] = d.groupby("symbol", sort=False)["close"].shift(1)

        if actions is None or len(actions) == 0 or "close_hfq" not in (actions.columns if actions is not None else []):
            d["adj_factor"] = 1.0
            out = d[["symbol", "trade_date", "adj_factor", "prev_close_raw"]].copy()
            out.attrs["meta"] = {
                "actions_version": actions_version,
                "data_gap": "无后复权收盘数据，adj_factor 全部置 1.0（DATA_GAP）",
            }
            return out

        hfq = actions[["symbol", "trade_date", "close_hfq"]].copy()
        hfq["close_hfq"] = pd.to_numeric(hfq["close_hfq"], errors="coerce")
        d = d.merge(hfq, on=["symbol", "trade_date"], how="left")
        raw = d["close"].where(d["close"] > 0)
        d["adj_factor"] = (d["close_hfq"] / raw).fillna(1.0)

        out = d[["symbol", "trade_date", "adj_factor", "prev_close_raw"]].copy()
        out.attrs["meta"] = {"actions_version": actions_version, "data_gap": None}
        return out
