"""分钟行情抓取器协议与离线实现（migration.html §05：范本 crawler/market_fetch.py）。

承接 ``mfa/crawler/market_fetch.py`` 的 ``fetch(dates, symbols, out_minute_dir, qps, cancel_check)``
范式与按日 zip 落盘格式，并承接 ``freshness.py`` 的 ``PlaceholderMinuteFetcher`` 的 DATA_GAP 占位语义。

提供两个离线可运行实现，使 freshness / refresh 流程无需网络即可端到端跑通：

- :class:`SyntheticUsMinuteFetcher`：确定性合成美股 1min，按日写 ``<out_dir>/<YYYY-MM>/<YYYYMMDD>_1min.zip``
  （每股一个 CSV，列与原 15min 镜像一致），返回 ``status ∈ {ok, partial, data_gap, cancelled}`` 的汇总
  （镜像原抓取器返回形状）。无网络、纯计算。
- :class:`PlaceholderFetcher`：不落盘，仅声明缺口，返回 ``status="DATA_GAP"``（占位接入点）。

设计取舍：合成路径用与 ``synthetic.py`` 一致的 seeded RNG 思路独立生成（本模块不 import synthetic，
避免 market 依赖链），保证可复现且无外部依赖。
"""

from __future__ import annotations

import csv
import datetime as _dt
import io
import math
import os
import tempfile
import zipfile
from pathlib import Path
from typing import Callable, Optional, Protocol, runtime_checkable

import numpy as np

from alphaforge.core.utils import content_hash, get_logger

log = get_logger("alphaforge.providers.crawlers.fetchers")

# 落盘 CSV 列（与 mfa 15min 镜像同列：时间/代码/名称/开收高低/量额）。
_CSV_HEADER = ["time", "symbol", "name", "open", "close", "high", "low", "volume", "amount"]

# 合成实现的网格：常规交易日 09:30–16:00（含 16:00 收盘 bar），共 391 根 1min bar。
_RTH_OPEN_MIN = 9 * 60 + 30
_RTH_CLOSE_MIN = 16 * 60
_TRADING_MINUTES_PER_YEAR = 252.0 * (_RTH_CLOSE_MIN - _RTH_OPEN_MIN)

# 合成标的起始价（与 synthetic.py 同口径子集，无须 import 即可独立生成）。
_SYNTH_START_PX: dict[str, float] = {
    "AAPL": 185.0, "MSFT": 410.0, "NVDA": 850.0, "AMZN": 175.0, "GOOGL": 145.0,
    "META": 490.0, "TSLA": 240.0, "JPM": 195.0, "XOM": 110.0, "JNJ": 155.0,
    "SPY": 510.0,
}
_DEFAULT_START_PX = 100.0
_DEFAULT_VOL = 0.30  # 年化波动率默认
_DEFAULT_DRIFT = 0.08


@runtime_checkable
class Fetcher(Protocol):
    """分钟行情抓取器协议（market_fetch 范式）。

    实现 ``fetch`` 即可被 freshness / refresh 流程驱动；真实供应商接入后替换实现即可，
    上层无需改动。
    """

    kind: str

    def fetch(
        self,
        dates: list[str],
        symbols: list[str],
        out_dir: str,
        qps: float = 3.0,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> dict:
        """抓取 ``dates × symbols`` 的分钟线写入 ``out_dir``，返回抓取汇总 dict。"""
        ...


def _minute_grid() -> list[str]:
    """常规交易日 1min 网格 ['09:30', ..., '16:00']（391 根）。"""
    out: list[str] = []
    for m in range(_RTH_OPEN_MIN, _RTH_CLOSE_MIN + 1):
        out.append(f"{m // 60:02d}:{m % 60:02d}")
    return out


def _sym_seed(symbol: str, base_seed: int) -> int:
    """每 symbol 确定性子种子（与 synthetic.py 同构）。"""
    h = 0
    for ch in str(symbol):
        h = (h * 131 + ord(ch)) & 0xFFFFFFFF
    return (base_seed * 1000003 + h) & 0x7FFFFFFF


def _gen_symbol_day_rows(symbol: str, date: str, base_seed: int, grid: list[str]) -> list[list]:
    """为单股单日生成 1min 行 [time, open, close, high, low, volume, amount]（确定性）。"""
    p0 = _SYNTH_START_PX.get(symbol.upper(), _DEFAULT_START_PX)
    # 子种子混入日期，使不同日路径不同但确定。
    day_int = int(date.replace("-", ""))
    rng = np.random.default_rng((_sym_seed(symbol, base_seed) ^ (day_int * 2654435761)) & 0x7FFFFFFF)
    n = len(grid)
    dt = 1.0 / _TRADING_MINUTES_PER_YEAR
    sigma_bar = _DEFAULT_VOL * math.sqrt(dt)
    drift_bar = (_DEFAULT_DRIFT - 0.5 * _DEFAULT_VOL * _DEFAULT_VOL) * dt
    z = rng.standard_normal(n)
    log_ret = drift_bar + sigma_bar * z
    close = (p0 * np.exp(np.cumsum(log_ret))).astype("float64")
    open_ = np.empty_like(close)
    open_[0] = p0
    open_[1:] = close[:-1]
    span = np.abs(log_ret) * close * 1.5 + close * 1e-4
    extra = np.abs(rng.standard_normal(n)) * span * 0.5
    high = np.maximum(np.maximum(open_, close) + extra, np.maximum(open_, close))
    low = np.minimum(np.maximum(np.minimum(open_, close) - extra, close * 0.01), np.minimum(open_, close))
    # U 型成交量。
    x = np.linspace(0.0, 1.0, n)
    u = 0.6 + 1.8 * (np.power(x - 0.5, 2) * 4.0)
    u = u / u.mean()
    scale = max(1.0, 5.0e9 / p0)
    volume = np.maximum(np.round(scale * (0.7 + 0.6 * rng.random(n)) * u), 0.0)
    amount = close * volume
    rows: list[list] = []
    for i, t in enumerate(grid):
        rows.append([
            f"{date} {t}", round(float(open_[i]), 4), round(float(close[i]), 4),
            round(float(high[i]), 4), round(float(low[i]), 4),
            float(volume[i]), round(float(amount[i]), 2),
        ])
    return rows


def _is_trading_day(date: str) -> bool:
    """工作日即视为交易日（合成口径，不引入 market 假期表，保持本模块零市场依赖）。"""
    try:
        d = _dt.date.fromisoformat(date[:10])
    except ValueError:
        return False
    return d.weekday() < 5


def _write_day_zip(out_dir: str, date: str, sym_rows: dict[str, list[list]]) -> int:
    """原子写一天的 ``<YYYY-MM>/<YYYYMMDD>_1min.zip``（每股一个 CSV）。返回写入股票数。"""
    ymd = date.replace("-", "")
    month = date[:7]  # YYYY-MM
    zdir = Path(out_dir) / month
    zdir.mkdir(parents=True, exist_ok=True)
    final = zdir / f"{ymd}_1min.zip"
    fd, tmp = tempfile.mkstemp(prefix=f".{ymd}_1min.", suffix=".zip.tmp", dir=str(zdir))
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            for sym, rows in sym_rows.items():
                if not rows:
                    continue
                buf = io.StringIO()
                w = csv.writer(buf)
                w.writerow(_CSV_HEADER)
                for r in rows:
                    # r = [time, open, close, high, low, volume, amount]
                    w.writerow([r[0], sym, "", r[1], r[2], r[3], r[4], r[5], r[6]])
                zf.writestr(f"{sym}.csv", buf.getvalue())
        os.replace(tmp, final)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return sum(1 for r in sym_rows.values() if r)


class SyntheticUsMinuteFetcher:
    """确定性合成美股 1min 抓取器（离线、无网络、可复现）。

    按日写 ``<out_dir>/<YYYY-MM>/<YYYYMMDD>_1min.zip``，返回与 ``EastmoneyMinuteFetcher`` 同形状的汇总。
    非交易日（周末）按"源侧无数据"处理记为不可得日，模拟 DATA_GAP；交易日全部生成。
    """

    kind: str = "synthetic_us_1min"

    def __init__(self, seed: int = 20260618) -> None:
        self.seed = int(seed)

    def fetch(
        self,
        dates: list[str],
        symbols: list[str],
        out_dir: str,
        qps: float = 3.0,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> dict:
        """生成并落盘合成 1min，返回抓取汇总。

        Returns:
            ``{kind, status, fetched_dates, n_symbols, requested_symbols, unfetchable_days,
            would_fetch, write_errors, note}``，``status ∈ {ok, partial, data_gap, cancelled}``，
            镜像 ``EastmoneyMinuteFetcher.fetch`` 的返回形状。
        """
        dates = sorted(set(dates))
        symbols = [str(s).upper() for s in symbols]
        grid = _minute_grid()
        fetched: dict[str, int] = {}
        write_errors = 0

        for d in dates:
            if cancel_check is not None:
                try:
                    cancelled = bool(cancel_check())
                except Exception:  # noqa: BLE001
                    cancelled = True
                if cancelled:
                    return {
                        "kind": self.kind, "status": "cancelled",
                        "fetched_dates": sorted(fetched), "n_symbols": (max(fetched.values()) if fetched else 0),
                        "requested_symbols": len(symbols), "write_errors": write_errors,
                        "unfetchable_days": [x for x in dates if x not in fetched],
                        "would_fetch": len([x for x in dates if x not in fetched]),
                        "note": "用户取消合成 1min 抓取",
                    }
            if not _is_trading_day(d):
                continue  # 非交易日：源侧无数据，记为不可得（DATA_GAP）
            sym_rows = {sym: _gen_symbol_day_rows(sym, d, self.seed, grid) for sym in symbols}
            try:
                fetched[d] = _write_day_zip(out_dir, d, sym_rows)
            except Exception as exc:  # noqa: BLE001
                write_errors += 1
                log.warning("写合成 1min zip 失败 %s：%s", d, exc)

        unfetchable = [d for d in dates if d not in fetched]
        if fetched and not unfetchable:
            status = "ok"
        elif fetched:
            status = "partial"
        else:
            status = "data_gap"
        note = ("合成 1min（离线确定性）已写 %d 日；%d 日不可得（非交易日 / 写失败，标 DATA_GAP）"
                % (len(fetched), len(unfetchable)))
        return {
            "kind": self.kind, "status": status,
            "fetched_dates": sorted(fetched),
            "n_symbols": (max(fetched.values()) if fetched else 0),
            "requested_symbols": len(symbols),
            "unfetchable_days": unfetchable, "would_fetch": len(unfetchable),
            "write_errors": write_errors,
            "version": content_hash("synthetic_us_1min", self.seed),
            "note": note,
        }


class PlaceholderFetcher:
    """占位抓取器：不落盘、仅声明缺口（DATA_GAP）。

    承接 ``freshness.PlaceholderMinuteFetcher`` 语义，为真实 1min 源预留接入点。
    适配 :class:`Fetcher` 协议（接受完整签名，但忽略 out_dir / qps，不写任何文件）。
    """

    kind: str = "placeholder"

    def fetch(
        self,
        dates: list[str],
        symbols: list[str],
        out_dir: str = "",
        qps: float = 3.0,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> dict:
        """声明缺口，返回 DATA_GAP 汇总（不下载、不落盘）。"""
        dates = sorted(set(dates))
        return {
            "kind": self.kind, "status": "DATA_GAP",
            "fetched_dates": [], "n_symbols": 0,
            "requested_symbols": len(symbols),
            "unfetchable_days": dates, "would_fetch": len(dates),
            "write_errors": 0,
            "note": "占位抓取器：无真实 1min 数据源接入，缺口标 DATA_GAP（已预留接入点）。",
        }
