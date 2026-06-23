"""无未来函数 / PIT 泄漏检查（项目计划书 §10；技术规格 §2）。

提供可运行的 no-lookahead 测试：对随机抽样的 (symbol, 截断点) 重算因子，
要求截断点处的因子值与全样本一致（trailing-only 才能通过）。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from alphaforge.core.factors.registry import FactorRegistry


def no_lookahead_test(panel: pd.DataFrame, registry: FactorRegistry, factor_ids: list[str] | None = None,
                      n_samples: int = 6, seed: int = 20260618) -> dict:
    """对每个因子，截断面板到某 (symbol, time) 之前重算，比较该点因子值是否不变。"""
    rng = np.random.default_rng(seed)
    factor_ids = factor_ids or registry.ids()
    panel = panel.sort_values(["symbol", "trade_date", "minute_index"]).reset_index(drop=True)
    results = []
    syms = panel["symbol"].unique()
    for fid in factor_ids:
        spec, func = registry.get(fid)
        full = pd.to_numeric(func(panel), errors="coerce")
        full = full.reset_index(drop=True)
        ok = True
        max_diff = 0.0
        checked = 0
        for _ in range(n_samples):
            sym = syms[rng.integers(len(syms))]
            sym_rows = panel.index[panel["symbol"] == sym].to_numpy()
            if len(sym_rows) <= spec.lookback + 2:
                continue
            cut_pos = sym_rows[rng.integers(spec.lookback + 1, len(sym_rows))]
            # 截断：保留所有其它股票全量 + 该股票截断到 cut_pos（含），模拟在该时点可见信息
            mask = (panel["symbol"] != sym) | (panel.index <= cut_pos)
            sub = panel[mask].reset_index(drop=True)
            sub_val = pd.to_numeric(func(sub), errors="coerce").reset_index(drop=True)
            # 找 cut_pos 在 sub 中的位置（该股票最后一行）
            sub_idx = sub.index[(sub["symbol"] == sym)].to_numpy()
            if len(sub_idx) == 0:
                continue
            v_cut = sub_val.iloc[sub_idx[-1]]
            v_full = full.iloc[cut_pos]
            checked += 1
            if pd.isna(v_cut) and pd.isna(v_full):
                continue
            diff = abs(float(v_cut) - float(v_full)) if not (pd.isna(v_cut) or pd.isna(v_full)) else np.inf
            max_diff = max(max_diff, diff if np.isfinite(diff) else 1.0)
            if not np.isfinite(diff) or diff > 1e-6:
                ok = False
        results.append({"factor_id": fid, "pass": bool(ok), "checked": checked, "max_diff": round(float(max_diff), 9)})
    return {"all_pass": all(r["pass"] for r in results), "results": results}
