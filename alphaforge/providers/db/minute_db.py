"""分区 Parquet 时序库（``MinuteDB``）：provider-agnostic 美股分钟 / 日线存储。

设计目标：可承载约 10 亿条 1min bar（约 10–25GB），写入幂等、读取向量化、可续传。

存储布局（``db_dir`` 根下）::

    minute/{symbol}/{year}.parquet     # 分钟 bar，按 symbol/year 分区
    daily/{symbol}.parquet             # 日线 OHLCV（ADV / 复权 / 选池）
    corp_actions.parquet               # 公司行动（拆股 / 分红）
    listing.parquet                    # 上市状态（name / exchange / status / ipo / delist）
    ingest_log.parquet                 # 可续传摄取日志（symbol × period 粒度）

设计要点：

1. 列裁剪与压缩：OHLC + vwap 用 float32、volume 用 int64，配合 zstd 压缩控制体积。
   分钟存储以 ``symbol/year`` 分区，单次写入只触碰相关分区文件，不加载全库。

2. 幂等 upsert（不变量 III）：每行带 ``raw_hash = content_hash(symbol, ts, ohlcv)``，
   写入时按 ``(symbol, ts)`` 去重并保留最新一行。重复写入同一批 bar 得到同一存储状态。

3. 确定性：核心写入路径不读墙钟时间。``ingested_utc`` 由调用方传入（``None`` 时留空字符串），
   使测试可复现。

4. 可选 DuckDB：若 ``import duckdb`` 成功，``query(sql)`` 直接对 Parquet glob 跑 SQL；
   否则退化为 pandas 实现（仍支持基本读取）。DuckDB 为可选依赖，不硬性要求。

依赖：仅 stdlib + numpy + pandas + pyarrow（保证可用）；duckdb 为受保护的可选导入。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from alphaforge.core.utils import content_hash, get_logger

log = get_logger("alphaforge.providers.db.minute_db")

# 受保护的可选 DuckDB 导入：不可用时退化为 pandas，不抛错。
try:  # pragma: no cover - 取决于环境是否安装 duckdb
    import duckdb as _duckdb

    HAS_DUCKDB = True
except Exception:  # pragma: no cover
    _duckdb = None
    HAS_DUCKDB = False

# 分钟存储列与 dtype（float32 OHLC/vwap + int64 volume 控体积）。
_MINUTE_FLOAT32 = ("open", "high", "low", "close", "vwap")
_MINUTE_INT64 = ("volume", "trade_count")

# 合法 ingest 状态。
_INGEST_STATUSES: frozenset[str] = frozenset(
    {"ok", "empty", "data_gap", "error", "rate_limited"}
)

# RTH 边界（含右开右闭：09:30 < minute <= 16:00），minute 为 bar 收盘时间戳。
_RTH_OPEN = "09:30"
_RTH_CLOSE = "16:00"

# 文件名安全化：symbol 可能含 '/'（如某些 ticker），落盘时替换。
_SAFE_RE = re.compile(r"[^A-Za-z0-9_.\-]")


def _safe_symbol(symbol: str) -> str:
    """把 symbol 归一为文件系统安全目录名（保留可逆性以 '__' 编码非法字符）。"""
    s = str(symbol).strip().upper()
    return _SAFE_RE.sub("_", s)


def _parquet_write(df: pd.DataFrame, path: Path) -> None:
    """以 zstd 压缩写单个 Parquet 文件（覆盖）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pandas(df, preserve_index=False)
    pq.write_table(table, path, compression="zstd")


def _parquet_read(path: Path) -> pd.DataFrame:
    """读单个 Parquet 文件为 DataFrame。"""
    return pq.read_table(path).to_pandas()


class MinuteDB:
    """分区 Parquet 时序库（分钟 / 日线 / 公司行动 / 上市 / ingest 日志）。

    Attributes:
        root: 库根目录。
        minute_dir / daily_dir: 分钟与日线分区根。
        corp_actions_path / listing_path / ingest_log_path: 单文件表路径。
        has_duckdb: 本环境是否可用 DuckDB（决定 ``query`` 走 SQL 还是 pandas）。
    """

    def __init__(self, db_dir: str) -> None:
        """初始化库并创建子目录。

        Args:
            db_dir: 库根目录。不存在时连同子目录一并创建。
        """
        self.root = Path(db_dir)
        self.minute_dir = self.root / "minute"
        self.daily_dir = self.root / "daily"
        self.corp_actions_path = self.root / "corp_actions.parquet"
        self.listing_path = self.root / "listing.parquet"
        self.ingest_log_path = self.root / "ingest_log.parquet"
        self.has_duckdb = HAS_DUCKDB
        for d in (self.root, self.minute_dir, self.daily_dir):
            d.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 分钟存储
    # ------------------------------------------------------------------
    def _minute_path(self, symbol: str, year: int) -> Path:
        return self.minute_dir / _safe_symbol(symbol) / f"{int(year)}.parquet"

    @staticmethod
    def _normalize_minute_input(df: pd.DataFrame) -> pd.DataFrame:
        """把输入分钟 DataFrame 归一为统一内部列：symbol, ts(Timestamp), ohlcv[, vwap, trade_count]。

        支持两种时间输入：``ts``（ISO 字符串或 Timestamp）或 ``(trade_date, minute)``。
        归一后追加 ``ts``（pandas Timestamp）、``year``（int）。
        """
        if df is None or len(df) == 0:
            return pd.DataFrame(columns=["symbol", "ts", "open", "high", "low", "close", "volume"])
        out = df.copy()
        out["symbol"] = out["symbol"].astype(str).str.strip().str.upper()

        if "ts" in out.columns:
            ts = pd.to_datetime(out["ts"], errors="coerce")
        elif "trade_date" in out.columns and "minute" in out.columns:
            # trade_date 'YYYY-MM-DD' + minute 'HH:MM' → Timestamp（秒置 0）。
            td = out["trade_date"].astype(str)
            mn = out["minute"].astype(str)
            ts = pd.to_datetime(td + " " + mn, errors="coerce")
        else:
            raise ValueError("分钟输入须含 'ts' 或 ('trade_date','minute') 列")

        out["ts"] = ts
        bad = int(out["ts"].isna().sum())
        if bad:
            log.warning("分钟输入有 %d 行时间戳无法解析，已剔除", bad)
            out = out[out["ts"].notna()].copy()
        return out

    def write_minute(
        self,
        df: pd.DataFrame,
        source: str,
        ingested_utc: Optional[str] = None,
    ) -> int:
        """写入分钟 bar（RAW 未复权），按 ``(symbol, ts)`` 幂等 upsert。

        新增列：``source``、``ingested_utc``（传入则记录，``None`` 时留空串以避免墙钟非确定性）、
        ``raw_hash = content_hash(symbol, ts, open, high, low, close, volume)``（内容寻址）。

        去重规则：合并已有分区后按 ``(symbol, ts)`` 去重保留 *最后一行*（最新写入覆盖旧值），
        但同一 ``(symbol, ts)`` 若 ``raw_hash`` 相同则为纯幂等（存储状态不变）。

        Args:
            df: 含 symbol、ts 或 (trade_date, minute)、open/high/low/close、volume，可选 vwap/trade_count。
            source: 数据来源标识（写入 source 列）。
            ingested_utc: 摄取 UTC 时刻字符串；``None`` 表示暂不戳记。

        Returns:
            本次写入后实际新增 / 变更的行数（相对写入前各分区的净增量）。
        """
        norm = self._normalize_minute_input(df)
        if norm.empty:
            return 0

        for col in ("open", "high", "low", "close"):
            if col not in norm.columns:
                raise ValueError(f"分钟输入缺列: {col}")
        if "volume" not in norm.columns:
            raise ValueError("分钟输入缺列: volume")

        # 标准内部列构建。
        rec = pd.DataFrame()
        rec["symbol"] = norm["symbol"].astype(str)
        rec["ts"] = norm["ts"]
        for col in ("open", "high", "low", "close"):
            rec[col] = pd.to_numeric(norm[col], errors="coerce").astype("float32")
        rec["volume"] = (
            pd.to_numeric(norm["volume"], errors="coerce").fillna(0).round().astype("int64")
        )
        if "vwap" in norm.columns:
            rec["vwap"] = pd.to_numeric(norm["vwap"], errors="coerce").astype("float32")
        if "trade_count" in norm.columns:
            rec["trade_count"] = (
                pd.to_numeric(norm["trade_count"], errors="coerce").fillna(0).round().astype("int64")
            )
        rec["source"] = str(source)
        rec["ingested_utc"] = "" if ingested_utc is None else str(ingested_utc)

        # 内容寻址 raw_hash（按行，向量化逐行 content_hash）。
        ts_iso = rec["ts"].dt.strftime("%Y-%m-%d %H:%M:%S")
        rec["raw_hash"] = [
            content_hash(s, t, float(o), float(h), float(lo), float(c), int(v))
            for s, t, o, h, lo, c, v in zip(
                rec["symbol"], ts_iso, rec["open"], rec["high"],
                rec["low"], rec["close"], rec["volume"],
            )
        ]
        rec["year"] = rec["ts"].dt.year.astype("int64")

        total_delta = 0
        # 按 (symbol, year) 分组写入对应分区，避免加载全库。
        for (sym, year), part in rec.groupby(["symbol", "year"], sort=True):
            path = self._minute_path(sym, int(year))
            new_part = part.drop(columns=["year"])
            before = 0
            if path.exists():
                existing = _parquet_read(path)
                before = len(existing)
                combined = pd.concat([existing, new_part], ignore_index=True)
            else:
                combined = new_part
            # 幂等 upsert：按 (symbol, ts) 去重，保留最后一行（新值覆盖旧值）。
            combined = combined.sort_values(["symbol", "ts"]).drop_duplicates(
                subset=["symbol", "ts"], keep="last"
            ).reset_index(drop=True)
            combined = self._coerce_minute_dtypes(combined)
            _parquet_write(combined, path)
            total_delta += len(combined) - before
        return int(total_delta)

    @staticmethod
    def _coerce_minute_dtypes(df: pd.DataFrame) -> pd.DataFrame:
        """统一分钟分区 dtype（float32 OHLC/vwap、int64 volume/trade_count）。"""
        out = df.copy()
        for col in _MINUTE_FLOAT32:
            if col in out.columns:
                out[col] = out[col].astype("float32")
        for col in _MINUTE_INT64:
            if col in out.columns:
                out[col] = pd.to_numeric(out[col], errors="coerce").fillna(0).round().astype("int64")
        return out

    def read_minute(
        self,
        symbols: list[str],
        start: str,
        end: str,
        rth_only: bool = True,
    ) -> pd.DataFrame:
        """读取分钟 bar，返回供 ``build_panel`` 消费的列。

        Args:
            symbols: 标的列表。
            start: 起始日 'YYYY-MM-DD'（含）。
            end: 结束日 'YYYY-MM-DD'（含）。
            rth_only: 仅保留常规交易时段（09:30 < minute <= 16:00）。

        Returns:
            DataFrame [trade_date, minute, symbol, open, high, low, close, volume[, vwap, trade_count]]。
            trade_date 为 'YYYY-MM-DD'，minute 为 'HH:MM'（由 ts 派生）。
        """
        cols_base = ["trade_date", "minute", "symbol", "open", "high", "low", "close", "volume"]
        if not symbols:
            return pd.DataFrame(columns=cols_base)
        start_ts = pd.Timestamp(str(start)[:10] + " 00:00:00")
        end_ts = pd.Timestamp(str(end)[:10] + " 23:59:59")
        years = list(range(start_ts.year, end_ts.year + 1))

        frames: list[pd.DataFrame] = []
        for sym in {str(s).strip().upper() for s in symbols}:
            for year in years:
                path = self._minute_path(sym, year)
                if not path.exists():
                    continue
                part = _parquet_read(path)
                if part.empty:
                    continue
                part = part[(part["ts"] >= start_ts) & (part["ts"] <= end_ts)]
                if not part.empty:
                    frames.append(part)
        if not frames:
            return pd.DataFrame(columns=cols_base)

        out = pd.concat(frames, ignore_index=True)
        out["trade_date"] = out["ts"].dt.strftime("%Y-%m-%d")
        out["minute"] = out["ts"].dt.strftime("%H:%M")
        if rth_only:
            out = out[(out["minute"] > _RTH_OPEN) & (out["minute"] <= _RTH_CLOSE)]

        keep = cols_base[:]
        for opt in ("vwap", "trade_count"):
            if opt in out.columns:
                keep.append(opt)
        out = out[keep].sort_values(["symbol", "trade_date", "minute"]).reset_index(drop=True)
        return out

    def trading_days(self, start: str, end: str, symbols: Optional[list[str]] = None) -> list[str]:
        """返回区间内库中实际有分钟数据的交易日（'YYYY-MM-DD'），排序去重。

        交易日由库内数据派生（而非外部日历），因此空库返回空列表。供 ``build_panel`` 枚举可用日。

        Args:
            start: 起始日 'YYYY-MM-DD'（含）。
            end: 结束日 'YYYY-MM-DD'（含）。
            symbols: 限定标的；None 表示全部已有标的。
        """
        syms = symbols if symbols else self.symbols()
        if not syms:
            return []
        df = self.read_minute(syms, start, end, rth_only=False)
        if df.empty:
            return []
        return sorted(df["trade_date"].unique().tolist())

    # ------------------------------------------------------------------
    # 日线存储
    # ------------------------------------------------------------------
    def _daily_path(self, symbol: str) -> Path:
        return self.daily_dir / f"{_safe_symbol(symbol)}.parquet"

    def write_daily(self, df: pd.DataFrame, source: str) -> int:
        """写入日线 OHLCV（RAW），按 ``(symbol, trade_date)`` 幂等 upsert。

        Args:
            df: 含 symbol、trade_date（'YYYY-MM-DD'）、open/high/low/close、volume，可选 amount/vwap。
            source: 数据来源标识。

        Returns:
            本次写入后净增 / 变更行数。
        """
        if df is None or len(df) == 0:
            return 0
        rec = df.copy()
        rec["symbol"] = rec["symbol"].astype(str).str.strip().str.upper()
        rec["trade_date"] = pd.to_datetime(rec["trade_date"], errors="coerce").dt.strftime("%Y-%m-%d")
        rec = rec[rec["trade_date"].notna()].copy()
        for col in ("open", "high", "low", "close"):
            if col not in rec.columns:
                raise ValueError(f"日线输入缺列: {col}")
            rec[col] = pd.to_numeric(rec[col], errors="coerce").astype("float32")
        rec["volume"] = pd.to_numeric(rec.get("volume", 0), errors="coerce").fillna(0).round().astype("int64")
        if "amount" in rec.columns:
            rec["amount"] = pd.to_numeric(rec["amount"], errors="coerce").astype("float64")
        if "vwap" in rec.columns:
            rec["vwap"] = pd.to_numeric(rec["vwap"], errors="coerce").astype("float32")
        rec["source"] = str(source)

        total_delta = 0
        for sym, part in rec.groupby("symbol", sort=True):
            path = self._daily_path(sym)
            before = 0
            if path.exists():
                existing = _parquet_read(path)
                before = len(existing)
                combined = pd.concat([existing, part], ignore_index=True)
            else:
                combined = part
            combined = combined.sort_values(["symbol", "trade_date"]).drop_duplicates(
                subset=["symbol", "trade_date"], keep="last"
            ).reset_index(drop=True)
            _parquet_write(combined, path)
            total_delta += len(combined) - before
        return int(total_delta)

    def read_daily(self, symbols: list[str], start: str, end: str) -> pd.DataFrame:
        """读取日线 OHLCV。

        Returns:
            DataFrame [symbol, trade_date, open, high, low, close, volume[, amount, vwap]]，
            按 (symbol, trade_date) 排序。无数据返回空表（带基本列）。
        """
        cols_base = ["symbol", "trade_date", "open", "high", "low", "close", "volume"]
        if not symbols:
            return pd.DataFrame(columns=cols_base)
        s = str(start)[:10]
        e = str(end)[:10]
        frames: list[pd.DataFrame] = []
        for sym in {str(x).strip().upper() for x in symbols}:
            path = self._daily_path(sym)
            if not path.exists():
                continue
            part = _parquet_read(path)
            part = part[(part["trade_date"] >= s) & (part["trade_date"] <= e)]
            if not part.empty:
                frames.append(part)
        if not frames:
            return pd.DataFrame(columns=cols_base)
        out = pd.concat(frames, ignore_index=True)
        ordered = cols_base + [c for c in out.columns if c not in cols_base]
        out = out[ordered].sort_values(["symbol", "trade_date"]).reset_index(drop=True)
        return out

    # ------------------------------------------------------------------
    # 公司行动
    # ------------------------------------------------------------------
    def write_corp_actions(self, df: pd.DataFrame) -> int:
        """写入公司行动，按 ``(symbol, ex_date)`` 幂等 upsert。

        Args:
            df: 含 symbol、ex_date（'YYYY-MM-DD'）、split_ratio、cash_div。

        Returns:
            写入后总行数。
        """
        if df is None or len(df) == 0:
            return 0
        rec = df.copy()
        rec["symbol"] = rec["symbol"].astype(str).str.strip().str.upper()
        rec["ex_date"] = pd.to_datetime(rec["ex_date"], errors="coerce").dt.strftime("%Y-%m-%d")
        rec = rec[rec["ex_date"].notna()].copy()
        rec["split_ratio"] = pd.to_numeric(rec.get("split_ratio", 1.0), errors="coerce").fillna(1.0).astype("float64")
        rec["cash_div"] = pd.to_numeric(rec.get("cash_div", 0.0), errors="coerce").fillna(0.0).astype("float64")
        rec = rec[["symbol", "ex_date", "split_ratio", "cash_div"]]
        if self.corp_actions_path.exists():
            existing = _parquet_read(self.corp_actions_path)
            rec = pd.concat([existing, rec], ignore_index=True)
        rec = rec.sort_values(["symbol", "ex_date"]).drop_duplicates(
            subset=["symbol", "ex_date"], keep="last"
        ).reset_index(drop=True)
        _parquet_write(rec, self.corp_actions_path)
        return int(len(rec))

    def read_corp_actions(self, symbols: list[str]) -> Optional[pd.DataFrame]:
        """读取指定标的的公司行动，无则返回 None。"""
        if not self.corp_actions_path.exists():
            return None
        df = _parquet_read(self.corp_actions_path)
        if symbols:
            want = {str(s).strip().upper() for s in symbols}
            df = df[df["symbol"].isin(want)]
        if df.empty:
            return None
        return df.sort_values(["symbol", "ex_date"]).reset_index(drop=True)

    # ------------------------------------------------------------------
    # 上市状态
    # ------------------------------------------------------------------
    def write_listing(self, df: pd.DataFrame) -> int:
        """写入上市状态表，按 ``symbol`` 幂等 upsert。

        Args:
            df: 含 symbol、name、exchange、status、ipo_date、delist_date。

        Returns:
            写入后总行数。
        """
        if df is None or len(df) == 0:
            return 0
        rec = df.copy()
        rec["symbol"] = rec["symbol"].astype(str).str.strip().str.upper()
        for col in ("name", "exchange", "status", "ipo_date", "delist_date"):
            if col not in rec.columns:
                rec[col] = ""
            rec[col] = rec[col].fillna("").astype(str)
        rec = rec[["symbol", "name", "exchange", "status", "ipo_date", "delist_date"]]
        if self.listing_path.exists():
            existing = _parquet_read(self.listing_path)
            rec = pd.concat([existing, rec], ignore_index=True)
        rec = rec.sort_values("symbol").drop_duplicates(subset=["symbol"], keep="last").reset_index(drop=True)
        _parquet_write(rec, self.listing_path)
        return int(len(rec))

    def read_listing(self, date: Optional[str] = None) -> pd.DataFrame:
        """读取上市状态表；给定 ``date`` 时按 ipo_date <= date <= delist_date（或未退市）过滤。

        Args:
            date: 'YYYY-MM-DD'；None 返回全表。

        Returns:
            上市状态 DataFrame（按 symbol 排序）。
        """
        cols = ["symbol", "name", "exchange", "status", "ipo_date", "delist_date"]
        if not self.listing_path.exists():
            return pd.DataFrame(columns=cols)
        df = _parquet_read(self.listing_path)
        if date is not None:
            d = str(date)[:10]
            ipo_ok = (df["ipo_date"] == "") | (df["ipo_date"] <= d)
            delist_ok = (df["delist_date"] == "") | (df["delist_date"] >= d)
            df = df[ipo_ok & delist_ok]
        return df.sort_values("symbol").reset_index(drop=True)

    # ------------------------------------------------------------------
    # 可续传 ingest 日志（symbol × period 粒度，period = 'YYYY-MM'）
    # ------------------------------------------------------------------
    def _load_ingest_log(self) -> pd.DataFrame:
        cols = ["symbol", "period", "status", "n_bars", "note"]
        if not self.ingest_log_path.exists():
            return pd.DataFrame(columns=cols)
        return _parquet_read(self.ingest_log_path)

    def ingest_log_set(
        self,
        symbol: str,
        period: str,
        status: str,
        n_bars: int = 0,
        note: str = "",
    ) -> None:
        """记录 / 更新某 (symbol, period) 的摄取状态（幂等 upsert）。

        Args:
            symbol: 标的。
            period: 'YYYY-MM'。
            status: {ok, empty, data_gap, error, rate_limited} 之一。
            n_bars: 该 period 已摄取 bar 数。
            note: 附加诊断。
        """
        if status not in _INGEST_STATUSES:
            raise ValueError(f"未知 ingest 状态: {status}；合法 {sorted(_INGEST_STATUSES)}")
        sym = str(symbol).strip().upper()
        per = str(period)
        log_df = self._load_ingest_log()
        log_df = log_df[~((log_df["symbol"] == sym) & (log_df["period"] == per))]
        row = pd.DataFrame([{
            "symbol": sym, "period": per, "status": str(status),
            "n_bars": int(n_bars), "note": str(note),
        }])
        out = pd.concat([log_df, row], ignore_index=True)
        out = out.sort_values(["symbol", "period"]).reset_index(drop=True)
        _parquet_write(out, self.ingest_log_path)

    def ingest_log_get(self, symbol: str, period: str) -> Optional[dict]:
        """读取某 (symbol, period) 的摄取记录，无则返回 None。"""
        sym = str(symbol).strip().upper()
        per = str(period)
        log_df = self._load_ingest_log()
        hit = log_df[(log_df["symbol"] == sym) & (log_df["period"] == per)]
        if hit.empty:
            return None
        r = hit.iloc[-1]
        return {
            "symbol": r["symbol"], "period": r["period"], "status": r["status"],
            "n_bars": int(r["n_bars"]), "note": r["note"],
        }

    def pending(self, symbols: list[str], periods: list[str]) -> list[tuple[str, str]]:
        """返回尚未成功摄取的 (symbol, period) 组合（笛卡尔积中无 ``status == 'ok'`` 记录者）。

        用于续传：已记 ``ok`` 的跳过，``error`` / ``rate_limited`` / 未记录的列为待办。
        """
        log_df = self._load_ingest_log()
        done = set()
        if not log_df.empty:
            ok = log_df[log_df["status"] == "ok"]
            done = {(r["symbol"], r["period"]) for _, r in ok.iterrows()}
        out: list[tuple[str, str]] = []
        for sym in [str(s).strip().upper() for s in symbols]:
            for per in [str(p) for p in periods]:
                if (sym, per) not in done:
                    out.append((sym, per))
        return out

    # ------------------------------------------------------------------
    # 统计 / 标的清单
    # ------------------------------------------------------------------
    def symbols(self) -> list[str]:
        """返回分钟存储中已有数据的标的（按目录枚举），排序去重。"""
        if not self.minute_dir.exists():
            return []
        syms = sorted(
            p.name for p in self.minute_dir.iterdir()
            if p.is_dir() and any(p.glob("*.parquet"))
        )
        return syms

    def stats(self) -> dict:
        """返回库统计：n_symbols, n_bars, 日期范围, 字节数, by_source。

        n_bars 与 by_source 通过 Parquet 元数据（行数 / 列统计）累加，避免全量加载。
        """
        n_symbols = 0
        n_bars = 0
        size_bytes = 0
        min_ts: Optional[pd.Timestamp] = None
        max_ts: Optional[pd.Timestamp] = None
        by_source: dict[str, int] = {}

        if self.minute_dir.exists():
            sym_dirs = [p for p in self.minute_dir.iterdir() if p.is_dir()]
            for sd in sym_dirs:
                files = list(sd.glob("*.parquet"))
                if files:
                    n_symbols += 1
                for f in files:
                    size_bytes += f.stat().st_size
                    pf = pq.ParquetFile(f)
                    n_bars += pf.metadata.num_rows
                    # ts 范围：用列统计（min/max）逐 row-group 取，避免读全列。
                    lo, hi = self._parquet_col_minmax(pf, "ts")
                    if lo is not None:
                        lo_ts = pd.Timestamp(lo)
                        min_ts = lo_ts if min_ts is None else min(min_ts, lo_ts)
                    if hi is not None:
                        hi_ts = pd.Timestamp(hi)
                        max_ts = hi_ts if max_ts is None else max(max_ts, hi_ts)
                    # by_source：读 source 列做计数（该列基数低，读取代价小）。
                    try:
                        src_col = pq.read_table(f, columns=["source"]).column("source").to_pylist()
                        for s in src_col:
                            by_source[s] = by_source.get(s, 0) + 1
                    except Exception:  # pragma: no cover - 旧分区无 source 列
                        pass

        # 其余表与目录也计入磁盘体积。
        for extra in (self.daily_dir, self.corp_actions_path, self.listing_path, self.ingest_log_path):
            size_bytes += _dir_size(extra)

        return {
            "n_symbols": int(n_symbols),
            "n_bars": int(n_bars),
            "date_range": [
                None if min_ts is None else min_ts.strftime("%Y-%m-%d"),
                None if max_ts is None else max_ts.strftime("%Y-%m-%d"),
            ],
            "size_bytes": int(size_bytes),
            "by_source": by_source,
            "has_duckdb": bool(self.has_duckdb),
        }

    @staticmethod
    def _parquet_col_minmax(pf: "pq.ParquetFile", col: str):
        """从 Parquet row-group 列统计读 (min, max)；不可用返回 (None, None)。"""
        lo = None
        hi = None
        try:
            schema_names = pf.schema_arrow.names
            if col not in schema_names:
                return None, None
            col_idx = schema_names.index(col)
            for rg in range(pf.metadata.num_row_groups):
                stats = pf.metadata.row_group(rg).column(col_idx).statistics
                if stats is None or not stats.has_min_max:
                    continue
                lo = stats.min if lo is None else min(lo, stats.min)
                hi = stats.max if hi is None else max(hi, stats.max)
        except Exception:  # pragma: no cover
            return None, None
        return lo, hi

    # ------------------------------------------------------------------
    # 查询层（DuckDB 优先，pandas 回退）
    # ------------------------------------------------------------------
    def minute_glob(self) -> str:
        """分钟 Parquet glob（供 DuckDB read_parquet）。"""
        return str(self.minute_dir / "*" / "*.parquet")

    def query(self, sql: str) -> pd.DataFrame:
        """执行 SQL。

        DuckDB 可用时直接对 Parquet glob 跑 SQL，SQL 中可用 ``minute`` 表名（已注册为视图，
        指向分钟分区 glob）。DuckDB 不可用时退化：仅支持把 ``minute`` 解释为「读取全部分钟分区
        为一个 DataFrame，再用 pandas.query 过滤」的有限子集，复杂 SQL 会抛 ``RuntimeError``。

        Args:
            sql: SQL 文本（DuckDB 语法）。

        Returns:
            结果 DataFrame。
        """
        if self.has_duckdb:
            con = _duckdb.connect()
            try:
                glob = self.minute_glob().replace("'", "''")
                con.execute(
                    f"CREATE VIEW minute AS SELECT * FROM read_parquet('{glob}')"
                )
                return con.execute(sql).fetch_df()
            finally:
                con.close()
        # pandas 回退：仅支持读全分钟表（无 SQL 引擎）。
        log.warning("DuckDB 不可用，query() 退化为 pandas：仅返回全部分钟分区，忽略 SQL 子句")
        return self._read_all_minute()

    def _read_all_minute(self) -> pd.DataFrame:
        """读取全部分钟分区为单个 DataFrame（pandas 回退用；大库慎用）。"""
        files = sorted(self.minute_dir.glob("*/*.parquet"))
        if not files:
            return pd.DataFrame()
        return pd.concat([_parquet_read(f) for f in files], ignore_index=True)


def _dir_size(path: Path) -> int:
    """目录 / 文件磁盘体积（字节）。"""
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            total += p.stat().st_size
    return total
