"""标的池（universe）：指数 ETF + 大盘股精选集 + 指数成分加载。

为真实美股回填提供可选标的池，所有调用均可离线返回一个稳健默认（megacaps ∪ ETFs），
不依赖网络 / 密钥；指数全量成分（S&P 500 / Nasdaq-100 / Russell 1000）需 CSV 或 LISTING_STATUS
回调时方加载，否则降级到默认并记一条警告（绝不静默伪造成分）。

- :data:`INDEX_ETFS`   常见宽基 / 风格指数 ETF（含 SPY / QQQ / IWM）。
- :data:`MEGA_CAPS`    跨行业大盘股精选集（~110 个知名美股），作为保证可用的默认。
- :func:`load_universe`   按名称加载标的池（etfs / megacaps / sp500 / nasdaq100 / russell1000 / major）。
- :func:`dump_universe_csv`   持久化一份标的列表到 ``data/universe/{name}.csv``。

依赖：core.utils（get_logger）、config（DATA_HOME 解析相对路径）、stdlib。不触网。
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Callable, Optional

from alphaforge.core.utils import get_logger

log = get_logger("alphaforge.providers.ingest.universe")

# 常见宽基 / 风格 / 板块指数 ETF（含三大宽基 SPY / QQQ / IWM 与道指 DIA）。
INDEX_ETFS: list[str] = [
    "SPY", "QQQ", "IWM", "DIA",          # S&P500 / Nasdaq100 / Russell2000 / Dow
    "VOO", "IVV", "VTI",                 # 标普 / 全市场
    "VUG", "VTV",                        # 成长 / 价值
    "VEA", "VWO", "EFA", "EEM",          # 发达 / 新兴海外
    "XLK", "XLF", "XLE", "XLV",          # 板块：科技 / 金融 / 能源 / 医疗
    "XLY", "XLP", "XLI", "XLU",          # 可选消费 / 必需消费 / 工业 / 公用
    "XLB", "XLRE", "XLC",                # 材料 / 房地产 / 通信
    "SMH", "SOXX",                       # 半导体
    "ARKK",                              # 主动创新
    "AGG", "TLT", "LQD", "HYG",          # 债券宽基 / 长债 / 投资级 / 高收益
    "GLD", "SLV", "USO",                 # 黄金 / 白银 / 原油
]

# 跨行业大盘股精选集（~110 个知名美股，按行业聚类）。作为保证可离线使用的默认成分。
# 选取标准：长期大盘 / 流动性充足 / 行业代表性；非任何指数的实时官方成分快照。
MEGA_CAPS: list[str] = [
    # 信息技术 / 半导体 / 软件
    "AAPL", "MSFT", "NVDA", "AVGO", "ORCL", "CRM", "ADBE", "AMD", "QCOM", "TXN",
    "INTC", "INTU", "AMAT", "MU", "LRCX", "ADI", "KLAC", "NOW", "PANW", "SNPS",
    "CDNS", "CSCO", "IBM", "ACN", "MSI", "ANET",
    # 通信服务 / 互联网媒体
    "GOOGL", "GOOG", "META", "NFLX", "DIS", "CMCSA", "T", "VZ", "TMUS", "CHTR",
    # 可选消费 / 零售 / 出行
    "AMZN", "TSLA", "HD", "MCD", "NKE", "LOW", "SBUX", "BKNG", "TJX", "ABNB",
    "MAR", "GM", "F",
    # 必需消费
    "WMT", "PG", "KO", "PEP", "COST", "PM", "MO", "MDLZ", "CL", "TGT", "KHC",
    # 金融
    "BRK.B", "JPM", "V", "MA", "BAC", "WFC", "GS", "MS", "AXP", "SCHW", "C",
    "BLK", "SPGI", "CB", "PYPL", "PGR", "BX",
    # 医疗健康
    "UNH", "JNJ", "LLY", "MRK", "ABBV", "PFE", "TMO", "ABT", "DHR", "BMY",
    "AMGN", "GILD", "CVS", "MDT", "ISRG", "VRTX", "ELV",
    # 工业
    "CAT", "BA", "HON", "GE", "UPS", "RTX", "UNP", "DE", "LMT", "ADP", "GD",
    # 能源
    "XOM", "CVX", "COP", "SLB", "EOG", "MPC", "PSX",
    # 材料 / 公用 / 房地产
    "LIN", "SHW", "FCX", "NEE", "DUK", "SO", "AMT", "PLD", "EQIX",
]

# 涉及指数的 name（须保证 SPY / QQQ / IWM 等指数 ETF 在结果中）。
_INDEX_NAMES: frozenset[str] = frozenset({"sp500", "nasdaq100", "russell1000", "major"})

# 合法 name 集合。
_VALID_NAMES: frozenset[str] = frozenset(
    {"etfs", "megacaps", "sp500", "nasdaq100", "russell1000", "major"}
)


def _normalize(tickers) -> list[str]:
    """去重 + 大写 + 去空白 + 保序（简单归一化）。"""
    seen: set[str] = set()
    out: list[str] = []
    for t in tickers:
        u = str(t).strip().upper()
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _default_universe() -> list[str]:
    """保证可离线的默认：megacaps ∪ ETFs。"""
    return _normalize(list(MEGA_CAPS) + list(INDEX_ETFS))


def _universe_dir(dir: str = "data/universe") -> Path:
    """解析标的池目录：相对路径落到可写工作区 DATA_HOME。"""
    p = Path(dir)
    if p.is_absolute():
        return p
    try:
        from alphaforge.config import DATA_HOME
        return Path(DATA_HOME) / dir
    except Exception:  # noqa: BLE001 — config 不可用时退回 cwd 相对
        return p


def _read_csv_tickers(path: Path) -> list[str]:
    """从 CSV 读取 ticker（每行一个，或带表头的 symbol / ticker 列；取首个非空字段）。"""
    tickers: list[str] = []
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    if not rows:
        return tickers
    # 判定是否有表头：首行含 'symbol' / 'ticker'。
    header = [c.strip().lower() for c in rows[0]]
    col_idx = 0
    data_rows = rows
    if "symbol" in header or "ticker" in header:
        col_idx = header.index("symbol") if "symbol" in header else header.index("ticker")
        data_rows = rows[1:]
    for r in data_rows:
        if not r:
            continue
        cell = r[col_idx] if col_idx < len(r) else r[0]
        cell = (cell or "").strip()
        if cell:
            tickers.append(cell)
    return tickers


def load_universe(
    name: str,
    *,
    csv_path: Optional[str] = None,
    listing_fetch: Optional[Callable[[], list[str]]] = None,
) -> list[str]:
    """按名称加载标的池。

    Args:
        name: 标的池名称，取自 {``etfs``, ``megacaps``, ``sp500``, ``nasdaq100``,
            ``russell1000``, ``major``}。``major`` = megacaps ∪ ETFs（保证可离线的默认）。
        csv_path: 显式 CSV 路径（覆盖默认查找位置 ``data/universe/{name}.csv``）。
            对指数名（sp500 / nasdaq100 / russell1000）有效。
        listing_fetch: 可选回调，返回 ticker 列表（如封装 Alpha Vantage LISTING_STATUS）。
            当指数 CSV 不存在时使用，结果记一条来源注记。

    Returns:
        归一化（去重 + 大写）的 ticker 列表。指数名结果始终并入 :data:`INDEX_ETFS`。

    指数全量成分的加载优先级：显式 csv_path → ``data/universe/{name}.csv`` →
    ``listing_fetch`` 回调 → 降级到 megacaps ∪ ETFs（记一条警告，提示需 CSV / LISTING_STATUS）。
    """
    key = str(name).strip().lower()
    if key not in _VALID_NAMES:
        raise ValueError(f"未知 universe 名称 {name!r}，须取自 {sorted(_VALID_NAMES)}")

    if key == "etfs":
        return _normalize(INDEX_ETFS)
    if key == "megacaps":
        return _normalize(MEGA_CAPS)
    if key == "major":
        return _default_universe()

    # 指数名（sp500 / nasdaq100 / russell1000）：CSV → listing_fetch → 降级默认。
    tickers = _load_index_constituents(key, csv_path=csv_path, listing_fetch=listing_fetch)
    # 指数名始终并入指数 ETF（保证 SPY / QQQ / IWM 存在）。
    if key in _INDEX_NAMES:
        tickers = list(tickers) + list(INDEX_ETFS)
    return _normalize(tickers)


def _load_index_constituents(
    key: str,
    *,
    csv_path: Optional[str],
    listing_fetch: Optional[Callable[[], list[str]]],
) -> list[str]:
    """加载指数全量成分（CSV → listing_fetch → 降级默认 + 警告）。"""
    # 1) 显式 csv_path 或默认位置 data/universe/{key}.csv。
    candidate = Path(csv_path) if csv_path else (_universe_dir() / f"{key}.csv")
    if candidate.exists():
        try:
            tickers = _read_csv_tickers(candidate)
            if tickers:
                log.info("universe %s：从 CSV 加载 %d 个成分（%s）",
                         key, len(tickers), candidate)
                return tickers
            log.warning("universe %s：CSV %s 为空，回退", key, candidate)
        except Exception as exc:  # noqa: BLE001
            log.warning("universe %s：读取 CSV %s 失败（%r），回退", key, candidate, exc)

    # 2) listing_fetch 回调。
    if listing_fetch is not None:
        try:
            fetched = listing_fetch()
            tickers = _normalize(fetched or [])
            if tickers:
                log.info("universe %s：经 listing_fetch 加载 %d 个成分（注：为活跃上市全集，"
                         "非该指数官方成分，建议另以官方成分 CSV 校正）", key, len(tickers))
                return tickers
            log.warning("universe %s：listing_fetch 返回空，回退默认", key)
        except Exception as exc:  # noqa: BLE001
            log.warning("universe %s：listing_fetch 失败（%r），回退默认", key, exc)

    # 3) 降级到 megacaps ∪ ETFs，明确警告全量成分需 CSV / LISTING_STATUS。
    log.warning(
        "universe %s：无成分 CSV（%s）且无可用 listing_fetch，降级为 megacaps ∪ ETFs。"
        "如需该指数全量成分，请提供 data/universe/%s.csv（每行一个 ticker）或传入 "
        "listing_fetch（如封装 Alpha Vantage LISTING_STATUS）。",
        key, _universe_dir() / f"{key}.csv", key,
    )
    return _default_universe()


def dump_universe_csv(name: str, tickers: list[str],
                      dir: str = "data/universe") -> str:
    """把一份标的列表持久化到 ``{dir}/{name}.csv``（每行一个 ticker，带 'symbol' 表头）。

    Args:
        name: 文件名（不含扩展名），如 ``"sp500"``。
        tickers: ticker 列表（写前归一化去重 + 大写）。
        dir: 目标目录（相对路径落到 DATA_HOME）。

    Returns:
        写入文件的绝对路径（字符串）。
    """
    norm = _normalize(tickers)
    out_dir = _universe_dir(dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["symbol"])
        for t in norm:
            writer.writerow([t])
    log.info("universe %s：已写入 %d 个 ticker 到 %s", name, len(norm), path)
    return str(path)
