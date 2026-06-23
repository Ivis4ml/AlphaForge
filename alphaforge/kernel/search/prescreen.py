"""候选因子预筛（技术规格 §11 预筛层：LLM + 硬规则，先不回测）。

硬规则：DSL 可求值、产出有限且非常量、与已有因子非高度重复（|corr|<0.95）、有经济机制。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from alphaforge.core.factors import dsl
from alphaforge.core.utils import get_logger

log = get_logger("alphaforge.kernel.search.prescreen")


def prescreen(candidates: list[dict], panel: pd.DataFrame, existing_factor_cols: list[str], sample_rows: int = 20000) -> list[dict]:
    """返回带 pass/reason 的候选列表（保留全部，标注是否通过）。

    抽样按【整只股票】而非随机行：滚动窗口因子（ret_W/vol_W/roll…）依赖每只股票的时间连续性，
    随机抽行会打断序列、使滚动结果几乎全 NaN，导致一切候选都被误判"有效值过少"（修复 4→0）。
    """
    if len(panel) > sample_rows and "symbol" in panel.columns:
        syms = panel["symbol"].drop_duplicates().tolist()
        per_sym = max(1, len(panel) // max(1, len(syms)))
        n_syms = max(20, sample_rows // per_sym)
        keep = set(syms[:: max(1, len(syms) // n_syms)][:n_syms]) if len(syms) > n_syms else set(syms)
        sort_cols = [c for c in ("symbol", "trade_date", "minute_index") if c in panel.columns]
        sample = panel[panel["symbol"].isin(keep)]
        sample = sample.sort_values(sort_cols) if sort_cols else sample
    else:
        sample = panel
    out = []
    for c in candidates:
        verdict = {"pass": True, "reasons": []}
        try:
            vals = dsl.evaluate(c["dsl_spec"], sample)
            vals = pd.to_numeric(vals, errors="coerce")
        except Exception as e:  # noqa: BLE001
            out.append({**c, "prescreen": {"pass": False, "reasons": [f"DSL 求值失败: {e}"]}})
            continue
        finite = vals.replace([np.inf, -np.inf], np.nan).dropna()
        if len(finite) < max(50, 0.05 * len(sample)):
            verdict["pass"] = False
            verdict["reasons"].append("有效值过少（缺失/非有限过多）")
        elif finite.nunique() < 5:
            verdict["pass"] = False
            verdict["reasons"].append("近似常量，无横截面区分度")
        if not c.get("mechanism"):
            verdict["pass"] = False
            verdict["reasons"].append("缺经济机制说明")
        # 重复性：与已有因子相关
        dup = _max_abs_corr(vals, sample, existing_factor_cols)
        if dup is not None and dup > 0.95:
            verdict["pass"] = False
            verdict["reasons"].append(f"与已有因子高度重复(|corr|={dup:.2f})")
        verdict["max_abs_corr_existing"] = None if dup is None else round(float(dup), 4)
        out.append({**c, "prescreen": verdict})
    n_pass = sum(1 for c in out if c["prescreen"]["pass"])
    log.info("预筛：%d 候选 -> 通过 %d", len(out), n_pass)
    return out


def _max_abs_corr(vals: pd.Series, sample: pd.DataFrame, cols: list[str]) -> float | None:
    cols = [c for c in cols if c in sample.columns]
    if not cols:
        return None
    best = 0.0
    v = vals.reindex(sample.index)
    for c in cols:
        pair = pd.concat([v, pd.to_numeric(sample[c], errors="coerce")], axis=1).dropna()
        if len(pair) < 50 or pair.iloc[:, 0].std() == 0 or pair.iloc[:, 1].std() == 0:
            continue
        corr = abs(pair.iloc[:, 0].corr(pair.iloc[:, 1]))
        if np.isfinite(corr):
            best = max(best, corr)
    return best
