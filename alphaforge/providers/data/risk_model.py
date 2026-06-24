"""市场 beta 风险模型（Round 4：把"真 alpha"与"对指数加杠杆的 beta"分开）。

动机（做策略反馈）：很多人赚的只是 beta（板块整体涨），看似有超额、若来自高 beta 只等于
对指数加杠杆，不是真 alpha。因子研究工具若只报原始 IC/收益，会系统性奖励"恰好载在高 beta 名字上"
的伪因子。本模块给每股算相对基准指数的滚动市场 beta，供横截面中性化与组合归因把市场暴露剥离出去。

PIT 安全：beta_t 只用 [t-W, t-1] 的日收益（滚动窗后 shift(1) 截到 t-1），当日收益不进当日暴露。
缺真实行业/市值与 PIT 成分历史，本模块只做【单指数市场 beta】，size/行业仍是成交额代理（见 DATA_GAPS）；
不得据此宣称"已完成风险中性化"，只能说"已加市场 beta 中性化"。

数据接入（迁移自 mfa：原 mfa.data.sources.load_daily / load_index_daily）：
AlphaForge 无 mfa.data.sources，改由 providers 的 DataSource 取数。日线用
``SyntheticUsSource(cfg).read_daily(symbols, start, end)``；基准/指数用市场基准符号
（``get_market(cfg.market.market_id).benchmark_symbols()[0]``，如 SPY）经同一数据源读取，
并由 close.pct_change() 派生单日收益 ret，复刻原 load_index_daily 的 [trade_date, close, ret] 形态。
beta/PCA 数学口径与 mfa 完全一致（滚动 cov/var、shift(1) PIT、economy SVD + MP 信号数、锚点重估前向填充、符号对齐）。
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from alphaforge.config import AppConfig
from alphaforge.market import get_market
from alphaforge.providers.synthetic import SyntheticUsSource


def _benchmark_symbol(cfg: AppConfig) -> str:
    """市场基准符号（美股为 SPY）：beta 归因与统计载荷的指数口径。"""
    spec = get_market(cfg.market.market_id)
    return spec.benchmark_symbols()[0]


def _data_window(cfg: AppConfig, dates: list[str], window: int, buffer: int = 5) -> tuple[str, str]:
    """据目标交易日与窗口长度，回推一个含暖机区的取数日期窗口 [start, end]（ISO 'YYYY-MM-DD'）。

    原 mfa 的 load_daily 读全历史，AlphaForge 合成源按窗口生成；故须显式回推足够日历日以覆盖
    window+buffer 个交易日的暖机区，再交由数据源的 trading_days 截到实际交易日。回推按"交易日
    粗换算"（约 252/365 折算）放大日历跨度并留富余，保证暖机交易日数充足。
    """
    end = str(dates[-1])[:10]
    first = datetime.strptime(str(dates[0])[:10], "%Y-%m-%d").date()
    # 交易日 -> 日历日粗换算并留富余：(window+buffer) 个交易日约需 (window+buffer)*7/5 个日历日，
    # 另加 10 天硬富余覆盖假期，保证暖机交易日数不少于 window+buffer。
    back_calendar_days = int((window + buffer) * 7 / 5) + 10
    start = (first - timedelta(days=back_calendar_days)).isoformat()
    return start, end


def _load_index_daily(cfg: AppConfig, index_code: str, start: str, end: str) -> pd.DataFrame:
    """读取基准指数日线并派生单日收益，复刻 mfa.data.sources.load_index_daily 的输出形态。

    返回 [trade_date, close, ret]（升序）；ret = close.pct_change()。缺数据返回空表（同列）。
    """
    src = SyntheticUsSource(cfg)
    daily = src.read_daily([index_code], start, end)
    if daily is None or daily.empty:
        return pd.DataFrame(columns=["trade_date", "close", "ret"])
    df = daily[["trade_date", "close"]].sort_values("trade_date").reset_index(drop=True)
    df["ret"] = df["close"].pct_change()
    return df[["trade_date", "close", "ret"]]


def _load_daily(cfg: AppConfig, syms: list[str], start: str, end: str) -> pd.DataFrame:
    """读取一批个股日线，复刻 mfa.data.sources.load_daily 的最小输出（symbol/trade_date/close）。

    合成源（含 split/div 调整）已自洽于其价格路径，等价于原 hfq=True 的复权日线口径。
    """
    src = SyntheticUsSource(cfg)
    daily = src.read_daily(list(syms), start, end)
    if daily is None or daily.empty:
        return pd.DataFrame(columns=["symbol", "trade_date", "close"])
    return daily[["symbol", "trade_date", "close"]].copy()


def _common_calendar_spine(idx: pd.DataFrame, dates: list[str], window: int, buffer: int = 5) -> pd.DataFrame:
    """共同交易日"脊柱"：以指数日历为准，截到 [dates[0] 前 window+buffer 个交易日, dates[-1]]。

    beta 与统计载荷共用此脊柱，保证两者收益矩阵在同一交易日历上、中性化阶梯可比（评审 M-3/集成）。
    返回带 trade_date/close/ret 的指数行切片（升序）；个股各自 reindex 到此脊柱再算相邻日收益。
    """
    import bisect
    idx_sorted = idx.sort_values("trade_date").reset_index(drop=True)
    cal = idx_sorted["trade_date"].tolist()
    lo_i = max(0, bisect.bisect_left(cal, dates[0]) - (window + buffer))
    hi_i = bisect.bisect_right(cal, dates[-1])
    return idx_sorted.iloc[lo_i:hi_i].reset_index(drop=True)


def _beta_cache_key(cfg: AppConfig, index_code: str, dates: list[str], window: int, min_periods: int) -> str:
    """beta 缓存键（PIT 安全，与 universe._universe_cache_key 同风格）。

    键含窗口、min_periods、指数代码、区间首末日与长度、口径版本、数据快照名；
    换数据/换窗口/跨区间自动失效。给定相同键 beta 确定可复现，仅用 as-of 日及之前数据。
    """
    parts = [str(window), str(min_periods), index_code, dates[0], dates[-1], str(len(dates)),
             cfg.caliber_version, Path(cfg.data.root).name]
    return hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()


def compute_rolling_beta(
    cfg: AppConfig,
    symbols: list[str],
    dates: list[str],
    index_code: str | None = None,
    window: int = 60,
    min_periods: int = 40,
    use_cache: bool = True,
) -> pd.DataFrame:
    """返回 DataFrame[symbol, trade_date, beta, beta_imputed]，覆盖 dates 内的全部 (symbol, trade_date)。

    口径：个股后复权日收益对基准指数日收益做 trailing window 日 OLS 斜率（cov/var），
    beta 截到 t-1（shift(1)）保证 PIT。日线源用 read_daily 的【含暖机区间】，滚动后切到 dates，
    故 [start] 前的暖机自动满足（指数与个股均回推足够历史，见 _data_window）。

    NaN 处理（评审 H4）：历史不足 min_periods、停牌缺失或新上市的票，beta 为 NaN。挂入横截面中性化前
    必须无 NaN，否则 normalize.neutralize 会静默剔除整批短上市票，造成与上市时长相关的样本选择偏差。
    据此用【该交易日截面中位数】填补，整日全 NaN 则填 1.0（与市场同步），并置 beta_imputed=True，
    调用方据 beta_imputed 比例向用户提示填补占比。
    """
    spec = get_market(cfg.market.market_id)
    index_code = index_code or _benchmark_symbol(cfg)
    syms = sorted({spec.normalize_symbol(s) for s in symbols})
    ddates = sorted(dates)
    cache_path = Path(cfg.data.cache_dir) / "beta" / f"b_{_beta_cache_key(cfg, index_code, ddates, window, min_periods)}.parquet"
    if use_cache and cache_path.exists():
        try:
            return pd.read_parquet(cache_path)
        except Exception:  # noqa: BLE001
            pass   # 缓存损坏则照常重算

    start, end = _data_window(cfg, ddates, window)
    idx = _load_index_daily(cfg, index_code, start, end)
    daily = _load_daily(cfg, syms, start, end)
    full = pd.MultiIndex.from_product([syms, ddates], names=["symbol", "trade_date"]).to_frame(index=False)
    if idx.empty or daily.empty:
        # 缺指数/日线：全部 imputed=1.0，诚实标 DATA_GAP（调用方据 imputed 比例提示，不静默假装已中性化）
        out = full.assign(beta=1.0, beta_imputed=True)
        return out

    # 共同交易日"脊柱"：以指数日历为准，截到 [dates[0] 前 window+buffer 个交易日, dates[-1]] 暖机区间，
    # 个股价格 reindex 到该日历后各自算【相邻交易日】收益（停牌缺价 → 该处收益为 NaN，不会跨停牌区间复合），
    # 与指数单日收益在同一日历上配对，满足 must-fix#1"在共同交易日上各自算相邻日收益"（评审 M-3）。
    spine = _common_calendar_spine(idx, ddates, window)   # 与统计载荷共用脊柱，保证同日历可比
    spine_dates = spine["trade_date"].tolist()
    iret = pd.Series(spine["ret"].to_numpy(dtype=float))   # 指数单日收益（脊柱日历，首行用脊柱外前一日价，仍为合法单日收益）
    dset = set(ddates)
    rows: list[pd.DataFrame] = []
    for sym, g in daily.groupby("symbol", sort=False):
        close = g.set_index("trade_date")["close"].reindex(spine_dates)   # 对齐到共同日历；停牌/未上市日为 NaN
        sret = close.pct_change().reset_index(drop=True)                  # 相邻交易日收益；跨停牌处自动为 NaN
        # trailing window OLS 斜率 = cov(个股, 指数)/var(指数)，shift(1) 使 beta_t 仅用到 t-1（PIT）
        cov = sret.rolling(window, min_periods=min_periods).cov(iret)
        var = iret.rolling(window, min_periods=min_periods).var()
        beta = (cov / var).shift(1)
        df = pd.DataFrame({"trade_date": spine_dates, "beta": beta.to_numpy()})
        sub = df.loc[df["trade_date"].isin(dset), ["trade_date", "beta"]].copy()
        sub["symbol"] = sym
        rows.append(sub)

    panel_beta = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["trade_date", "beta", "symbol"])
    m = full.merge(panel_beta, on=["symbol", "trade_date"], how="left")
    m["beta_imputed"] = m["beta"].isna()
    med = m.groupby("trade_date")["beta"].transform("median")   # 缺失用该交易日截面中位数填
    m["beta"] = m["beta"].fillna(med).fillna(1.0)               # 整日全 NaN 退回 1.0（与市场同步）
    out = m[["symbol", "trade_date", "beta", "beta_imputed"]].reset_index(drop=True)

    if use_cache:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            out.to_parquet(cache_path, index=False)
        except Exception:  # noqa: BLE001
            pass   # 缓存写失败不影响主流程
    return out


# --- 统计风险模型（PCA，Round 5） ------------------------------------------
# 诚实边界：统计协方差方向（PC）是【数据驱动协动】的分解，无经济标签，符号与顺序不稳定，
# 不是基本面行业/市值/Barra（DATA_GAP 不变，无真实行业/市值/PIT 成分历史）。前几个 PC 往往是
# 市场/大盘风格的统计影子（与单指数 beta 高度共线）。本模块仅作诊断，描述历史协方差暴露，非预测。
# 不用 sklearn；用 numpy 经济 SVD 取前 K 个右奇异向量。

def _pca_cache_key(cfg: AppConfig, symbols: list[str], dates: list[str], window: int, k: int,
                   reestimate_freq: int, min_periods: int) -> str:
    sym_hash = hashlib.md5(",".join(symbols).encode("utf-8")).hexdigest()[:10]
    parts = [str(window), str(k), str(reestimate_freq), str(min_periods), dates[0], dates[-1],
             str(len(dates)), sym_hash, cfg.caliber_version, Path(cfg.data.root).name]
    return hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()


def _topk_loadings(win: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """对窗口收益矩阵 win(T×N，已含 NaN) 取前 K 个统计协方差方向（右奇异向量=协方差特征向量）。

    返回 (loadings N×K, 特征值降序数组)。逐列去均值后把缺失填 0（缺失日不贡献协动），economy SVD。
    各方向符号未定（SVD 固有），由调用方与上期做 sign 对齐。
    """
    x = win.astype(float)
    col_mean = np.nanmean(x, axis=0)
    col_mean = np.where(np.isfinite(col_mean), col_mean, 0.0)
    x = x - col_mean
    x = np.where(np.isfinite(x), x, 0.0)   # 去均值后缺失填 0
    T = x.shape[0]
    # economy SVD：x = U S Vt，右奇异向量 Vt 的前 K 行 = 协方差 x'x/T 的前 K 特征向量
    n = x.shape[1]
    try:
        _, s, vt = np.linalg.svd(x, full_matrices=False)
    except np.linalg.LinAlgError:
        return np.zeros((n, k)), np.zeros(n)
    # economy SVD 仅给 min(T,N) 个奇异值；N>T 时补齐 N-T 个结构零特征值，
    # 使 _mp_signal_count 的 σ̄²=mean(eigvals)=trace/N（MP 白噪声基准），不被 trace/T 高估（评审 minor#1）。
    eigvals = (s ** 2) / max(T, 1)
    if eigvals.shape[0] < n:
        eigvals = np.concatenate([eigvals, np.zeros(n - eigvals.shape[0])])
    kk = min(k, vt.shape[0])
    load = vt[:kk].T            # N×kk
    if kk < k:                  # 维度不足补零列
        load = np.column_stack([load, np.zeros((load.shape[0], k - kk))])
    return load, eigvals


def _mp_signal_count(eigvals: np.ndarray, q: float) -> int:
    """Marchenko-Pastur 上界以上的特征值个数（"信号"主成分数，谱诊断披露用）。

    λ+ = σ̄²(1+√q)²，σ̄² 用特征值均值近似（白噪声基准）；超过 λ+ 的视为非噪声方向。
    """
    ev = eigvals[np.isfinite(eigvals)]
    if ev.size == 0:
        return 0
    sigma2 = float(np.mean(ev))
    lam_plus = sigma2 * (1.0 + np.sqrt(max(q, 0.0))) ** 2
    return int(np.sum(ev > lam_plus))


def compute_statistical_loadings(
    cfg: AppConfig,
    symbols: list[str],
    dates: list[str],
    index_code: str | None = None,
    window: int | None = None,
    k: int | None = None,
    reestimate_freq: int | None = None,
    min_periods: int | None = None,
    use_cache: bool = True,
) -> tuple[pd.DataFrame, dict]:
    """返回 (DataFrame[symbol, trade_date, pc1..pcK, loadings_imputed], 谱诊断 meta)。

    口径：以共同交易日脊柱构造个股相邻日收益矩阵；每个【重估锚点】用其【trailing window，严格早于锚点】
    的收益做经济 SVD 取前 K 个统计协方差方向（载荷=右奇异向量分量），锚点间前向填充（天然 PIT）。
    PIT 双保证：(a) 锚点 a 的窗口仅含脊柱中 trade_date<a 的行（不含 a）；(b) 某日用最近 ≤该日 的锚点载荷。
    缺数据股票（窗内有效收益不足 min_periods）K 个载荷填 0 + loadings_imputed=True，恒无 NaN
    （防 neutralize 静默剔除短上市票）。meta 含每锚点 MP 信号数/有效股票数/q=N/T 等谱诊断。
    """
    rm = cfg.risk_model
    window = window or rm.pca_window
    k = k or rm.pca_k
    reestimate_freq = reestimate_freq or rm.reestimate_freq
    min_periods = min_periods or rm.min_periods
    spec = get_market(cfg.market.market_id)
    index_code = index_code or _benchmark_symbol(cfg)
    syms = sorted({spec.normalize_symbol(s) for s in symbols})
    ddates = sorted(dates)
    pc_cols = [f"pc{i + 1}" for i in range(k)]

    cache_path = Path(cfg.data.cache_dir) / "pca" / f"p_{_pca_cache_key(cfg, syms, ddates, window, k, reestimate_freq, min_periods)}.parquet"
    meta_path = cache_path.with_suffix(".meta.json")
    if use_cache and cache_path.exists() and meta_path.exists():
        try:
            import json as _json
            return pd.read_parquet(cache_path), _json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass

    start, end = _data_window(cfg, ddates, window)
    idx = _load_index_daily(cfg, index_code, start, end)
    daily = _load_daily(cfg, syms, start, end)
    full = pd.MultiIndex.from_product([syms, ddates], names=["symbol", "trade_date"]).to_frame(index=False)
    empty_meta = {"available": False, "k": k, "window": window, "n_symbols": len(syms),
                  "note": "统计协方差方向（PC，数据驱动，非基本面行业/市值，DATA_GAP）"}
    if idx.empty or daily.empty:
        out = full.copy()
        for c in pc_cols:
            out[c] = 0.0
        out["loadings_imputed"] = True
        return out, {**empty_meta, "reason": "数据缺失"}

    spine = _common_calendar_spine(idx, ddates, window)
    spine_dates = spine["trade_date"].tolist()
    # 个股收益宽表（脊柱日历 × 股票）：reindex 后 pct_change，停牌处为 NaN
    cols = {}
    for sym, g in daily.groupby("symbol", sort=False):
        cols[sym] = g.set_index("trade_date")["close"].reindex(spine_dates).pct_change().to_numpy()
    R = pd.DataFrame(cols, index=spine_dates)        # T_spine × N（列只含有数据的股票）
    R = R.reindex(columns=syms)                       # 补齐全 syms 列（无数据股票整列 NaN）
    arr = R.to_numpy()
    spine_pos = {d: i for i, d in enumerate(spine_dates)}

    import bisect
    anchors = ddates[::reestimate_freq]
    anchor_loads: dict[str, np.ndarray] = {}          # anchor_date -> N×K（按 syms 顺序）
    anchor_valid: dict[str, np.ndarray] = {}          # anchor_date -> bool[N]（该锚点各股是否有足够历史）
    spectral: list[dict] = []
    prev_load: np.ndarray | None = None
    for a in anchors:
        ai = bisect.bisect_left(spine_dates, a)        # a 在脊柱中的位置；窗口取 [ai-window, ai) 严格早于 a
        lo = max(0, ai - window)
        win = arr[lo:ai, :]                            # T_win × N
        valid = np.array([np.sum(np.isfinite(win[:, j])) >= min_periods for j in range(win.shape[1])])
        load = np.zeros((len(syms), k))
        anchor_valid_mask = np.zeros(len(syms), dtype=bool)   # 该锚点哪些股票有足够历史（用于 imputed 判定，不靠零载荷反推）
        spec_row = {"anchor": a, "n_valid": int(valid.sum()), "t_win": int(win.shape[0]), "mp_signal": 0, "q": None}
        if valid.sum() >= k + 2 and win.shape[0] >= min_periods:
            sub = win[:, valid]                        # T_win × N_valid
            l_valid, eigvals = _topk_loadings(sub, k)  # N_valid × K
            q = sub.shape[1] / max(sub.shape[0], 1)
            spec_row["q"] = round(float(q), 3)
            spec_row["mp_signal"] = _mp_signal_count(eigvals, q)
            # sign 对齐：与上期载荷点积为负则翻转，减少 PC 符号抖动
            full_valid = np.zeros((len(syms), k))
            full_valid[valid, :] = l_valid
            if prev_load is not None:
                for kk in range(k):
                    if float(np.dot(full_valid[:, kk], prev_load[:, kk])) < 0:
                        full_valid[:, kk] *= -1
            load = full_valid
            prev_load = load
            anchor_valid_mask = np.asarray(valid, dtype=bool)
        anchor_loads[a] = load
        anchor_valid[a] = anchor_valid_mask
        spectral.append(spec_row)

    # 前向填充：每个目标日用 ≤该日 的最近锚点载荷与其 valid 掩码（imputed 据 valid 判定，不靠零载荷反推，评审 nit#2）
    anchor_keys = list(anchor_loads.keys())
    rows = []
    for d in ddates:
        ai = bisect.bisect_right(anchor_keys, d) - 1
        ld = anchor_loads[anchor_keys[ai]] if ai >= 0 else np.zeros((len(syms), k))
        vmask = anchor_valid[anchor_keys[ai]] if ai >= 0 else np.zeros(len(syms), dtype=bool)
        imp_all = (ai < 0)
        for si, sym in enumerate(syms):
            vec = ld[si]
            imputed = bool(imp_all or not vmask[si])     # 该股该锚点历史不足/未参与 PCA → imputed
            rows.append((sym, d, *[float(v) for v in vec], imputed))
    out = pd.DataFrame(rows, columns=["symbol", "trade_date", *pc_cols, "loadings_imputed"])

    meta = {**empty_meta, "available": True, "reestimate_freq": reestimate_freq, "min_periods": min_periods,
            "n_anchors": len(anchors), "imputed_ratio": round(float(out["loadings_imputed"].mean()), 4),
            "spectral": spectral,
            "mp_signal_last": (spectral[-1]["mp_signal"] if spectral else None),
            "q_last": (spectral[-1]["q"] if spectral else None),
            "caveat": ("统计协方差方向（PC）：数据驱动协动、无经济标签、符号与顺序不稳定，非基本面行业/市值（DATA_GAP）；"
                       "前几个 PC 与市场 beta 共线，剥离后 IC 下降不充分证明无独立 alpha；病态谱下塌缩可能是噪声投影伪影。")}
    if use_cache:
        try:
            import json as _json
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            out.to_parquet(cache_path, index=False)
            meta_path.write_text(_json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    return out, meta
