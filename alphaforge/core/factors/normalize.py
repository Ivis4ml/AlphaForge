"""横截面标准化（技术规格 §2/§5）。

流程：缺失/异常 → 横截面去极值（MAD/分位截断）→ 稳健标准化（median/MAD）→
可选对流动性/波动代理中性化 → 可选分桶。每个截面 = (trade_date, minute)。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

_MAD_SCALE = 1.4826


def winsorize_mad(s: pd.Series, k: float = 5.0) -> pd.Series:
    med = s.median()
    mad = (s - med).abs().median()
    if mad == 0 or np.isnan(mad):
        lo, hi = s.quantile(0.01), s.quantile(0.99)
    else:
        lo, hi = med - k * _MAD_SCALE * mad, med + k * _MAD_SCALE * mad
    return s.clip(lo, hi)


def robust_z(s: pd.Series) -> pd.Series:
    med = s.median()
    mad = (s - med).abs().median()
    if mad == 0 or np.isnan(mad):
        std = s.std()
        return (s - s.mean()) / std if std and not np.isnan(std) else s * 0.0
    return (s - med) / (_MAD_SCALE * mad)


def _standardize_one(s: pd.Series, k: float = 5.0) -> pd.Series:
    """单截面去极值 + 稳健标准化（与向量化路径数值等价的参照实现，退化组回退用）。"""
    return robust_z(winsorize_mad(s, k))


def standardize_cross_section(
    panel: pd.DataFrame, factor_col: str, by: tuple[str, ...] = ("trade_date", "minute"), k: float = 5.0,
    gkey: pd.Series | None = None,
) -> pd.Series:
    """对每个截面做去极值 + 稳健标准化，返回标准化后的因子暴露。

    全向量化：用单一整数分组键（一次 ngroup，避免对 Arrow-string 键重复构造 MultiIndex）做
    groupby.transform 的 Cython 内核；退化截面（MAD==0/NaN）的分位 winsorize 与 std 回退也整段
    向量化（不再逐组调 Python 函数），与参照实现 _standardize_one 逐元素等价（见 tests）。
    """
    s = pd.to_numeric(panel[factor_col], errors="coerce")
    scale = _MAD_SCALE
    # 整数分组键，复用于全部 transform。gkey 由调用方预计算并透传时直接复用（避免每次重做字符串 ngroup）。
    gid = gkey if gkey is not None else panel.groupby(list(by), sort=False).ngroup()

    def _t(x: pd.Series, how: str, *args):
        return x.groupby(gid, sort=False).transform(how, *args)

    # 1) winsorize_mad：常态组 med±k·scale·MAD；退化组（MAD==0/NaN）用组分位 q01/q99（与参照一致）
    med = _t(s, "median")
    mad = _t((s - med).abs(), "median")
    deg1 = mad.isna() | (mad == 0)
    lo = med - k * scale * mad
    hi = med + k * scale * mad
    if bool(deg1.any()):
        lo = lo.where(~deg1, _t(s, "quantile", 0.01))
        hi = hi.where(~deg1, _t(s, "quantile", 0.99))
    w = s.clip(lower=lo, upper=hi)

    # 2) robust_z：常态组 (w-med_w)/(scale·MAD_w)；退化组用 (w-mean)/std，std==0/NaN 时 → w*0（与参照一致）
    medw = _t(w, "median")
    madw = _t((w - medw).abs(), "median")
    deg2 = madw.isna() | (madw == 0)
    z = (w - medw) / (scale * madw)
    if bool(deg2.any()):
        stdw = _t(w, "std")                              # ddof=1，与 Series.std() 一致
        zstd = ((w - _t(w, "mean")) / stdw).where(stdw.notna() & (stdw != 0), w * 0.0)
        z = z.where(~deg2, zstd)

    # 与参照 groupby(dropna=True).transform 一致：分组键含 NaN 的行不归任何截面，输出 NaN
    # （ngroup 会把这些行并成 -1 的伪组，须显式置 NaN，否则与逐组参照不一致）
    key_na = panel[list(by)].isna().any(axis=1)
    if bool(key_na.any()):
        z = z.where(~key_na)
    return z


def neutralize(panel: pd.DataFrame, factor_col: str, against: list[str], by: tuple[str, ...] = ("trade_date", "minute")) -> pd.Series:
    """对给定风格列做横截面回归取残差（可选中性化）。"""
    def _resid(g: pd.DataFrame) -> pd.Series:
        y = g[factor_col]
        x = g[against].astype("float64")
        mask = y.notna() & x.notna().all(axis=1)
        out = pd.Series(np.nan, index=g.index)
        if mask.sum() < len(against) + 2:
            return out
        xm = np.column_stack([np.ones(mask.sum()), x[mask].to_numpy()])
        ym = y[mask].to_numpy()
        beta, *_ = np.linalg.lstsq(xm, ym, rcond=None)
        out.loc[mask] = ym - xm @ beta
        return out

    return panel.groupby(list(by), sort=False, group_keys=False).apply(_resid)
