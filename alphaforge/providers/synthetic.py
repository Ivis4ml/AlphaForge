"""确定性合成美股数据源（migration.html §05：无真实供应商时保证可离线端到端运行）。

种子化（``cfg.data.synthetic_seed``）GBM 风格价格路径，使全平台可复现 / 可回放。覆盖：

- 约 30 个真实美股 ticker（AAPL/MSFT/NVDA/... + SPY 基准），各自漂移 / 波动率。
- 交易日 = 区间内工作日 − NYSE 假期（``constants.NYSE_HOLIDAYS``）。
- 分钟网格来自 ``calendar.minute_grid(resolution)``；半日提前 13:00 收盘按网格截断。
- 日内 U 型成交量；逐 bar 合理 OHLC（open/close 来自路径，high/low 含 bar 内振幅）。
- ``amount = close × volume``。
- 注入若干 DATA_GAP 日（缺整日 bar）与两笔公司行动（一次 2:1 拆股、一次现金分红），
  使 ``corp_actions`` 有内容可调，下游复权 / 质量检查得到练习。

read_minute / read_daily / corp_actions / universe_candidates 严格一致（同一价格路径派生）。
性能目标：30 syms × ~25 天 × 1min 网格在 <2s 内构建（全向量化，无逐 bar Python 循环）。
"""

from __future__ import annotations

from datetime import date as _date, datetime, timedelta, timezone
from typing import Optional

import numpy as np
import pandas as pd

from alphaforge.market import get_market
from alphaforge.market.us_equity import constants as C
from alphaforge.providers.registry import DataSource, SourceStatus

# 约 30 个真实美股 ticker（SPY 作基准）。(symbol, 起始价, 年化漂移, 年化波动率)。
# 数值仅用于驱动合成路径，非真实市场参数。
_UNIVERSE_SPEC: tuple[tuple[str, float, float, float], ...] = (
    ("AAPL", 185.0, 0.12, 0.28),
    ("MSFT", 410.0, 0.14, 0.26),
    ("NVDA", 850.0, 0.35, 0.55),
    ("AMZN", 175.0, 0.16, 0.34),
    ("GOOGL", 145.0, 0.11, 0.30),
    ("META", 490.0, 0.20, 0.40),
    ("TSLA", 240.0, 0.05, 0.60),
    ("JPM", 195.0, 0.08, 0.24),
    ("XOM", 110.0, 0.04, 0.27),
    ("JNJ", 155.0, 0.03, 0.18),
    ("V", 275.0, 0.10, 0.22),
    ("PG", 160.0, 0.05, 0.17),
    ("UNH", 490.0, 0.07, 0.25),
    ("HD", 380.0, 0.06, 0.26),
    ("MA", 460.0, 0.11, 0.23),
    ("BAC", 38.0, 0.06, 0.30),
    ("DIS", 110.0, 0.02, 0.32),
    ("KO", 60.0, 0.04, 0.16),
    ("PEP", 170.0, 0.03, 0.18),
    ("CSCO", 50.0, 0.05, 0.24),
    ("INTC", 42.0, -0.05, 0.38),
    ("AMD", 165.0, 0.25, 0.52),
    ("NFLX", 600.0, 0.18, 0.42),
    ("CRM", 290.0, 0.12, 0.36),
    ("ADBE", 560.0, 0.10, 0.34),
    ("WMT", 60.0, 0.07, 0.18),
    ("CVX", 155.0, 0.03, 0.26),
    ("PFE", 28.0, -0.03, 0.28),
    ("ORCL", 120.0, 0.13, 0.30),
    ("SPY", 510.0, 0.09, 0.16),  # 基准（低波动率）
)

# 合成公司行动事件集（版本固化）。ex_date 在装配时按实际交易日重定位（见 corp_actions）。
_SYNTHETIC_ACTIONS_VERSION = "synthetic-corp-v1"

# 交易日年化折算（U.S. 约 252 交易日 / 年）。
_TRADING_DAYS_PER_YEAR = 252.0


class SyntheticUsSource(DataSource):
    """确定性合成美股数据源（DataSource 实现）。

    构造后即可被注册表登记或直接被 ``build_panel`` 使用。所有方法基于同一 seeded 路径派生，
    因此 minute / daily / corp_action / universe 自洽。
    """

    kind: str = "synthetic_us"
    capabilities: set[str] = {"intraday", "daily", "corp_action", "universe"}
    pit_level: str = "historical"  # 合成且固化，完全可回放

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.seed = int(getattr(cfg.data, "synthetic_seed", 20260618))
        self.resolution = str(cfg.data.resolution)
        self.market_id = str(cfg.market.market_id)
        self.spec = get_market(self.market_id)
        self._created_utc = datetime.now(timezone.utc).isoformat()
        # 价格路径缓存（按 (tuple(dates), tuple(symbols)) 记忆，避免重复装配）。
        self._minute_cache: dict[tuple, pd.DataFrame] = {}

    # ------------------------------------------------------------------
    # 健康 / 版本
    # ------------------------------------------------------------------
    def status(self) -> SourceStatus:
        return SourceStatus(ok=True, last_fetch_utc=self._created_utc, age_seconds=0.0,
                            detail="synthetic deterministic source")

    def version_tag(self) -> str:
        return f"{self.kind}:seed={self.seed}:{self.resolution}"

    # ------------------------------------------------------------------
    # 交易日 / 标的池
    # ------------------------------------------------------------------
    def trading_days(self, start: str, end: str) -> list[str]:
        """区间内交易日 = 工作日 − NYSE 假期。半日仍是交易日（仅 bar 截断）。"""
        s = _parse_date(start)
        e = _parse_date(end)
        out: list[str] = []
        cur = s
        one = timedelta(days=1)
        while cur <= e:
            iso = cur.isoformat()
            if cur.weekday() < 5 and iso not in C.NYSE_HOLIDAYS:
                out.append(iso)
            cur += one
        return out

    def all_symbols(self) -> list[str]:
        return [s[0] for s in _UNIVERSE_SPEC]

    def universe_candidates(self, dates: list[str]) -> list[str]:
        """候选标的池：全部合成 ticker（含基准 SPY）。归一化后排序去重。"""
        norm = sorted({self.spec.normalize_symbol(s) for s in self.all_symbols()})
        return norm

    def symbol_meta(self) -> pd.DataFrame:
        """标的静态属性（exchange / name），供 build_panel 填充。"""
        rows = []
        for sym, *_ in _UNIVERSE_SPEC:
            exch = "NYSE" if sym in {"JPM", "XOM", "JNJ", "V", "PG", "UNH", "HD", "MA",
                                     "BAC", "DIS", "KO", "WMT", "CVX", "ORCL"} else "NASDAQ"
            if sym == "SPY":
                exch = "NYSEARCA"
            rows.append({"symbol": sym, "exchange": exch, "name": f"{sym} (synthetic)"})
        return pd.DataFrame(rows)

    # ------------------------------------------------------------------
    # 公司行动（版本固化）
    # ------------------------------------------------------------------
    def corp_actions(self, symbols: list[str]) -> Optional[pd.DataFrame]:
        """合成公司行动：NVDA 一次 2:1 拆股、AAPL 一次现金分红。

        ex_date 取各 symbol 价格窗口中段交易日（在 read_minute / read_daily 已生成的窗口内重定位），
        以保证 ex_date 落在实际数据范围内、复权因子非平凡。无窗口信息时回退到固定占位日期。
        """
        norm = {self.spec.normalize_symbol(s) for s in symbols}
        events: list[dict] = []
        ex_nvda = self._mid_trading_day("NVDA")
        ex_aapl = self._mid_trading_day("AAPL")
        if "NVDA" in norm and ex_nvda is not None:
            events.append({"symbol": "NVDA", "ex_date": ex_nvda,
                           "split_ratio": 2.0, "cash_div": 0.0})
        if "AAPL" in norm and ex_aapl is not None:
            events.append({"symbol": "AAPL", "ex_date": ex_aapl,
                           "split_ratio": 1.0, "cash_div": 0.96})
        if not events:
            return None
        df = pd.DataFrame(events, columns=["symbol", "ex_date", "split_ratio", "cash_div"])
        df.attrs["actions_version"] = _SYNTHETIC_ACTIONS_VERSION
        return df

    @property
    def actions_version(self) -> str:
        return _SYNTHETIC_ACTIONS_VERSION

    def _mid_trading_day(self, symbol: str) -> Optional[str]:
        """取最近一次 read_minute 生成窗口的中段交易日（公司行动 ex_date 重定位锚）。"""
        if not self._last_dates:
            return None
        ds = self._last_dates
        return ds[len(ds) // 2]

    # 记录最近一次窗口（供 corp_actions 重定位 ex_date）。
    _last_dates: list[str] = []

    # ------------------------------------------------------------------
    # 价格路径生成（核心，全向量化）
    # ------------------------------------------------------------------
    def _gen_minute(self, dates: list[str], symbols: list[str]) -> pd.DataFrame:
        """生成分钟面板（OHLCV + amount）。向量化：一次性铺开 (sym × day × bar)。

        缺口（DATA_GAP）：每个非基准 symbol 按其哈希确定性地剔除 0–1 个交易日整日 bar，
        模拟缺包。SPY 基准始终完整。
        """
        dates = sorted(dates)
        self.__class__._last_dates = list(dates)
        norm_syms = sorted({self.spec.normalize_symbol(s) for s in symbols})
        spec_map = {s[0]: s for s in _UNIVERSE_SPEC}
        # 仅保留已知 ticker（未知 ticker 没有路径参数）。
        norm_syms = [s for s in norm_syms if s in spec_map]
        if not norm_syms or not dates:
            return _empty_minute_frame()

        grid_full = list(self.spec.calendar.minute_grid(self.resolution))
        n_bars_full = len(grid_full)
        n_days = len(dates)

        # 半日提前收盘：截断网格到 HALF_DAY_CLOSE。
        half_close = C.HALF_DAY_CLOSE
        day_is_half = np.array([d in C.NYSE_HALF_DAYS for d in dates], dtype=bool)

        frames: list[pd.DataFrame] = []
        dt = 1.0 / (_TRADING_DAYS_PER_YEAR * n_bars_full)  # 每 bar 时间步（年）

        # 日内 U 型成交量权重（开盘 / 收盘高，午盘低），全 symbol 共用形状。
        x = np.linspace(0.0, 1.0, n_bars_full)
        u_shape = 0.6 + 1.8 * (np.power(x - 0.5, 2) * 4.0)  # 端点高、中部低
        u_shape = u_shape / u_shape.mean()

        for sym in norm_syms:
            _, p0, mu, vol = spec_map[sym]
            rng = np.random.default_rng(self._sym_seed(sym))

            total_bars = n_days * n_bars_full
            # GBM 对数收益：drift - 0.5σ² 项 + σ√dt·Z。
            z = rng.standard_normal(total_bars)
            sigma_bar = vol * np.sqrt(dt)
            drift_bar = (mu - 0.5 * vol * vol) * dt
            log_ret = drift_bar + sigma_bar * z
            # 累积对数价格路径（bar 收盘价）。
            log_price = np.log(p0) + np.cumsum(log_ret)
            close = np.exp(log_price).astype("float64")

            # open = 上一 bar 收盘（首 bar 用 p0）。
            open_ = np.empty_like(close)
            open_[0] = p0
            open_[1:] = close[:-1]

            # bar 内振幅：用 |log_ret| 放大出 high/low 包络。
            span = np.abs(log_ret) * close * 1.5 + close * 1e-4
            hi_base = np.maximum(open_, close)
            lo_base = np.minimum(open_, close)
            extra = np.abs(rng.standard_normal(total_bars)) * span * 0.5
            high = hi_base + extra
            low = np.maximum(lo_base - extra, close * 0.01)  # 防非正
            high = np.maximum(high, np.maximum(open_, close))
            low = np.minimum(low, np.minimum(open_, close))

            # 成交量：基线 × U 型 × 随机扰动 × symbol 规模（高价股股数少）。
            scale = max(1.0, 5.0e9 / p0)  # 名义美元 ~常数 → 高价股股数少
            base_vol = scale * (0.7 + 0.6 * rng.random(total_bars))
            u_tiled = np.tile(u_shape, n_days)
            volume = np.maximum(np.round(base_vol * u_tiled), 0.0)

            # 装入长表。
            sym_dates = np.repeat(dates, n_bars_full)
            sym_minutes = np.tile(grid_full, n_days)
            df = pd.DataFrame({
                "trade_date": sym_dates,
                "minute": sym_minutes,
                "symbol": sym,
                "open": np.round(open_, 4),
                "high": np.round(high, 4),
                "low": np.round(low, 4),
                "close": np.round(close, 4),
                "volume": volume,
            })
            df["amount"] = (df["close"] * df["volume"]).astype("float64")

            # --- 半日截断：half-day 仅保留 <= HALF_DAY_CLOSE 的 bar ---
            if day_is_half.any():
                half_dates = {dates[i] for i in range(n_days) if day_is_half[i]}
                mask_drop = df["trade_date"].isin(half_dates) & (df["minute"] > half_close)
                if mask_drop.any():
                    df = df[~mask_drop]

            # --- DATA_GAP 注入：每个非基准 symbol 确定性剔除最多 1 个整日 ---
            if sym != "SPY" and n_days >= 4:
                gap_rng = np.random.default_rng(self._sym_seed(sym) ^ 0x9E3779B9)
                if gap_rng.random() < 0.5:  # 约半数 symbol 有缺口
                    gap_idx = int(gap_rng.integers(1, n_days - 1))  # 不剔首尾，保前收盘连续性
                    gap_day = dates[gap_idx]
                    df = df[df["trade_date"] != gap_day]

            frames.append(df)

        out = pd.concat(frames, ignore_index=True)
        return out

    def _sym_seed(self, symbol: str) -> int:
        """每 symbol 确定性子种子（与全局 seed 绑定）。"""
        h = 0
        for ch in symbol:
            h = (h * 131 + ord(ch)) & 0xFFFFFFFF
        return (self.seed * 1000003 + h) & 0x7FFFFFFF

    # ------------------------------------------------------------------
    # DataSource 读取接口
    # ------------------------------------------------------------------
    def read_minute(self, dates: list[str], symbols: list[str]) -> pd.DataFrame:
        """读取分钟线 [trade_date, minute, symbol, open, high, low, close, volume, amount]。"""
        key = (tuple(sorted(dates)), tuple(sorted(self.spec.normalize_symbol(s) for s in symbols)))
        if key in self._minute_cache:
            return self._minute_cache[key].copy()
        df = self._gen_minute(list(dates), list(symbols))
        self._minute_cache[key] = df
        return df.copy()

    def read_daily(self, symbols: list[str], start: str, end: str) -> pd.DataFrame:
        """读取日线：对分钟面板按 (symbol, trade_date) 聚合（open=首 bar，close=末 bar，量额求和）。

        与 read_minute 同源，保证日线 close 与当日末 bar close 一致，复权口径自洽。
        """
        dates = self.trading_days(start, end)
        minute = self.read_minute(dates, symbols)
        if minute.empty:
            return pd.DataFrame(columns=["symbol", "trade_date", "open", "high",
                                         "low", "close", "volume", "amount"])
        m = minute.sort_values(["symbol", "trade_date", "minute"])
        grp = m.groupby(["symbol", "trade_date"], sort=True)
        daily = grp.agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
            amount=("amount", "sum"),
        ).reset_index()
        return daily


def _parse_date(s: str) -> _date:
    """解析 'YYYY-MM-DD' 为 date。"""
    return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()


def _empty_minute_frame() -> pd.DataFrame:
    return pd.DataFrame(columns=["trade_date", "minute", "symbol", "open", "high",
                                 "low", "close", "volume", "amount"])
