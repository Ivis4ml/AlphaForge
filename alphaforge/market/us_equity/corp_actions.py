"""美股公司行动：split × (1 − div/close) 累乘 back-adjust（migration.html §09.1）。

口径：
- 分钟 OHLC 用未调整价；跨日收益用 close_adj = close × adj_factor。
- back-adjust（后视）因子：从最新一天往前累乘，使最新日 adj_factor=1.0，历史价向上 / 向下回算，
  保证收益序列在 split / 分红处连续。每个 ex_date 的单期调整因子 = split_ratio × (1 − cash_div/close_before)。
- prev_close_raw = 同 symbol 前一交易日未复权收盘（shift 1）。
- 事件集版本固化（actions_version），无行动时 adj_factor=1.0 并标 DATA_GAP（meta['data_gap']）。

返回 [symbol, trade_date, adj_factor, prev_close_raw]；版本 / 缺口信息挂在 ``.attrs['meta']``。
"""

from __future__ import annotations

import pandas as pd

from alphaforge.market.spec import CorporateActionModel


class UsCorporateAction(CorporateActionModel):
    """美股 split·div 累乘后复权模型。"""

    def adjust(self, daily: pd.DataFrame, actions: pd.DataFrame | None = None,
               actions_version: str = "none") -> pd.DataFrame:
        """计算每 (symbol, trade_date) 的 back-adjust 因子与前收盘。

        Args:
            daily: 未复权日线 [symbol, trade_date, ..., close]。
            actions: 公司行动 [symbol, ex_date, split_ratio, cash_div]（版本固化）；None 退化为无行动。
            actions_version: 事件集版本号（写入 meta，供回测引用具体版本）。
        """
        cols = ["symbol", "trade_date", "close"]
        d = daily[[c for c in cols if c in daily.columns]].copy()
        d["close"] = pd.to_numeric(d["close"], errors="coerce")
        d = d.sort_values(["symbol", "trade_date"]).reset_index(drop=True)

        # 前收盘（未复权）：同 symbol shift 1。
        d["prev_close_raw"] = d.groupby("symbol", sort=False)["close"].shift(1)

        if actions is None or len(actions) == 0:
            d["adj_factor"] = 1.0
            out = d[["symbol", "trade_date", "adj_factor", "prev_close_raw"]].copy()
            out.attrs["meta"] = {
                "actions_version": actions_version,
                "data_gap": "无公司行动事件集，adj_factor 全部置 1.0（DATA_GAP）",
            }
            return out

        # --- 构造每 (symbol, trade_date) 的单期调整因子 ---
        act = actions.copy()
        act["ex_date"] = act["ex_date"].astype(str)
        for col, default in (("split_ratio", 1.0), ("cash_div", 0.0)):
            if col not in act.columns:
                act[col] = default
            act[col] = pd.to_numeric(act[col], errors="coerce").fillna(default)
        # split_ratio 缺失（0 / NaN）视为 1（无拆分）。
        act.loc[act["split_ratio"] <= 0, "split_ratio"] = 1.0

        # 把行动事件按 (symbol, ex_date) 对齐到日线网格。
        d["_div"] = 0.0
        d["_split"] = 1.0
        key = d.set_index(["symbol", "trade_date"]).index
        # 合并：同一 (symbol, ex_date) 多条行动累乘 split、累加 div。
        agg = act.groupby(["symbol", "ex_date"]).agg(
            _split=("split_ratio", "prod"), _div=("cash_div", "sum")
        )
        mapping_split = agg["_split"].to_dict()
        mapping_div = agg["_div"].to_dict()
        d["_split"] = [mapping_split.get(k, 1.0) for k in key]
        d["_div"] = [mapping_div.get(k, 0.0) for k in key]

        # 单期调整因子 f_t = split_t × (1 − div_t / close_t)。close 缺失或 <=0 时只用 split。
        ratio = d["close"].where(d["close"] > 0)
        div_term = 1.0 - (d["_div"] / ratio).fillna(0.0)
        div_term = div_term.clip(lower=1e-9)  # 防止极端分红把因子打到非正。
        period_factor = d["_split"] * div_term

        # back-adjust：从最新往前累乘（最新日因子 = 1）。
        # 设最新日 t_N 的 adj=1；t 的 adj = ∏_{k>t} f_k（即未来所有调整事件的累乘）。
        def _back_adjust(g: pd.Series) -> pd.Series:
            # g 已按 trade_date 升序。reverse 累乘再 shift，使最新日 = 1。
            rev = g[::-1]
            cum = rev.cumprod().shift(1).fillna(1.0)
            return cum[::-1]

        d["adj_factor"] = (
            period_factor.groupby(d["symbol"], sort=False).transform(_back_adjust)
        )

        out = d[["symbol", "trade_date", "adj_factor", "prev_close_raw"]].copy()
        out.attrs["meta"] = {
            "actions_version": actions_version,
            "n_actions": int(len(act)),
            "data_gap": None,
        }
        return out
