"""中央面板装配 ``build_panel``（migration.html §07）：合成 / 真实数据 → 市场无关稳定面板。

结构移植自 A 股 ``mfa/data/panel.py``，按 US 泛化：市场规则全部经 ``MarketSpec`` 协议注入
（calendar / tradability / corporate_action / universe），core 与下游对市场无关。

装配顺序（与任务规格一致）：
  1. 取 MarketSpec；synthetic 时默认 SyntheticUsSource。
  2. 解析区间内有数据的交易日；symbols=None 则由 spec.universe.select 选池，否则归一化。
  3. minute = source.read_minute(dates, symbols)。
  4. daily / actions → spec.corporate_action.adjust → 合入 adj_factor + prev_close_raw。
  5. close_adj = close × adj_factor；vwap = amount/volume；vwap_adj = vwap × adj_factor。
  6. exchange / name 来自源元数据；spec.tradability.attach_flags 注入可交易性。
  7. session_bucket / minute_index / rth_flag / position_side / option_chain_ref。
  8. 排序、缓存 parquet（键含 cache_prefix）。
  9. 自检 schema.has_contract == []。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from alphaforge.core.schema import PANEL_COLUMNS, has_contract
from alphaforge.core.utils import content_hash, get_logger, read_json, safe_div, write_json
from alphaforge.market import get_market
from alphaforge.providers.registry import DataSource
from alphaforge.providers.synthetic import SyntheticUsSource

log = get_logger("alphaforge.providers.panel")

_DEFAULT_EXCHANGE = "NASDAQ"


def build_panel(
    cfg,
    start: str,
    end: str,
    symbols: Optional[list[str]] = None,
    use_cache: bool = True,
    source: Optional[DataSource] = None,
) -> tuple[pd.DataFrame, dict]:
    """构建 [start, end] 的市场无关 PIT 面板。

    Args:
        cfg: AppConfig（提供 data / market / universe / cache_prefix / caliber_version）。
        start: 起始日 'YYYY-MM-DD'。
        end: 结束日 'YYYY-MM-DD'。
        symbols: 显式标的列表；None 则经 spec.universe.select 选池。
        use_cache: 命中 / 写入 parquet 缓存。
        source: 数据源；None 且 cfg.data.synthetic 为 True 时用 SyntheticUsSource。

    Returns:
        (panel, meta)。panel 满足 STABLE_CONTRACT；meta 含口径版本 / 覆盖 / DATA_GAP / 选池信息。
    """
    spec = get_market(cfg.market.market_id)
    if source is None:
        source = _default_source(cfg, start, end)

    resolution = str(cfg.data.resolution)

    # --- 缓存键：cache_prefix + 区间 + 分辨率 + 标的哈希 ---
    if symbols is None:
        sym_tag = "auto"
    else:
        norm = sorted({spec.normalize_symbol(s) for s in symbols})
        sym_tag = content_hash("symset", norm)[:12]
    cache_key = f"{cfg.cache_prefix}__panel__{start}_{end}_{resolution}_{sym_tag}"
    cache_dir = Path(cfg.data.cache_dir)
    cache_path = cache_dir / f"{cache_key}.parquet"
    meta_path = cache_dir / f"{cache_key}.meta.json"
    if use_cache and cache_path.exists() and meta_path.exists():
        try:
            panel = pd.read_parquet(cache_path)
            meta = read_json(meta_path)
            log.info("命中面板缓存 %s（%d 行）", cache_path.name, len(panel))
            return panel, meta
        except Exception as exc:  # pragma: no cover - 缓存损坏则重算
            log.warning("面板缓存读取失败，重新装配：%s", exc)

    # --- 1) 交易日（区间内有数据的日）---
    if hasattr(source, "trading_days"):
        all_dates = list(source.trading_days(start, end))
    else:  # pragma: no cover - 非合成源回退到 spec 日历（首轮仅合成）
        all_dates = []
    minute = source.read_minute(all_dates, _candidate_or_all(source, symbols, spec, all_dates))
    available_dates = sorted(minute["trade_date"].unique().tolist()) if not minute.empty else []
    missing_dates = sorted(set(all_dates) - set(available_dates))

    if minute.empty or not available_dates:
        empty = _empty_panel()
        meta = _build_meta(cfg, spec, start, end, all_dates, available_dates, missing_dates,
                           uinfo={"mode": "empty"}, panel=empty, source=source,
                           caliber_events=[])
        return empty, meta

    # --- 2) 选池 / 归一化 ---
    daily_full = source.read_daily(_candidate_or_all(source, symbols, spec, all_dates), start, end)
    if symbols is None:
        uctx = {
            "daily": daily_full,
            "candidate_symbols": source.universe_candidates(available_dates)
            if hasattr(source, "universe_candidates") else [],
            "config": _universe_cfg_from_app(cfg),
        }
        chosen, uinfo = spec.universe.select(available_dates, uctx)
        if not chosen:  # 选池为空（阈值过严）→ 退回全候选，保证非空面板
            chosen = source.universe_candidates(available_dates) \
                if hasattr(source, "universe_candidates") else sorted(minute["symbol"].unique())
            uinfo = {**uinfo, "fallback": "selection empty → all candidates"}
        symbols_norm = sorted({spec.normalize_symbol(s) for s in chosen})
    else:
        symbols_norm = sorted({spec.normalize_symbol(s) for s in symbols})
        uinfo = {"mode": "explicit", "final_count": len(symbols_norm)}

    log.info("股票池 %d 只；可用交易日 %d（缺失 %d）",
             len(symbols_norm), len(available_dates), len(missing_dates))

    # --- 3) 分钟（限定到选定标的） ---
    minute = minute[minute["symbol"].isin(symbols_norm)].copy()
    if minute.empty:
        empty = _empty_panel()
        meta = _build_meta(cfg, spec, start, end, all_dates, available_dates, missing_dates,
                           uinfo=uinfo, panel=empty, source=source, caliber_events=[])
        return empty, meta

    # --- 4) 公司行动 → 复权因子 + 前收盘 ---
    daily = daily_full[daily_full["symbol"].isin(symbols_norm)].copy()
    actions = source.corp_actions(symbols_norm) if hasattr(source, "corp_actions") else None
    actions_version = getattr(actions, "attrs", {}).get("actions_version", "none") \
        if actions is not None else "none"
    try:
        adj = spec.corporate_action.adjust(daily, actions, actions_version=actions_version)
    except TypeError:  # 协议默认签名无 actions_version
        adj = spec.corporate_action.adjust(daily, actions)
    adj_meta = getattr(adj, "attrs", {}).get("meta", {})

    panel = minute.merge(adj[["symbol", "trade_date", "adj_factor", "prev_close_raw"]],
                         on=["symbol", "trade_date"], how="left")
    panel["adj_factor"] = pd.to_numeric(panel["adj_factor"], errors="coerce").fillna(1.0)

    # --- 5) 价格口径 ---
    panel["close"] = pd.to_numeric(panel["close"], errors="coerce")
    panel["close_adj"] = panel["close"] * panel["adj_factor"]
    panel["vwap"] = safe_div(panel["amount"], panel["volume"])
    panel["vwap_adj"] = panel["vwap"] * panel["adj_factor"]

    # --- 6) 标的属性 + 可交易性 ---
    if hasattr(source, "symbol_meta"):
        meta_df = source.symbol_meta()
        meta_df = meta_df.assign(symbol=meta_df["symbol"].map(spec.normalize_symbol))
        exch_map = dict(zip(meta_df["symbol"], meta_df["exchange"]))
        name_map = dict(zip(meta_df["symbol"], meta_df["name"]))
    else:  # pragma: no cover
        exch_map, name_map = {}, {}
    panel["exchange"] = panel["symbol"].map(exch_map).fillna(_DEFAULT_EXCHANGE)
    panel["name"] = panel["symbol"].map(name_map).fillna("")
    # 风险标记：低价股（< universe.min_price）记 risk_flag。
    min_price = float(getattr(cfg.universe, "min_price", 5.0))
    panel["risk_flag"] = panel["close"] < min_price

    tctx = {"tradability_cfg": None}  # 用 UsTradability 默认 LULD 配置
    panel = spec.tradability.attach_flags(panel, tctx)

    # --- 7) 时段 / 序号 / 占位列 ---
    panel["session_bucket"] = panel["minute"].map(spec.calendar.session_bucket_of)
    grid = sorted(panel["minute"].unique())
    minute_order = {m: i for i, m in enumerate(grid)}
    panel["minute_index"] = panel["minute"].map(minute_order).astype("int64")
    panel["rth_flag"] = panel["minute"].map(spec.calendar.is_rth)
    panel["position_side"] = 0
    panel["option_chain_ref"] = ""

    # --- 8) 列顺序对齐 schema + 排序 + 缓存 ---
    for col in PANEL_COLUMNS:
        if col not in panel.columns:
            panel[col] = np.nan
    ordered = list(PANEL_COLUMNS) + [c for c in panel.columns if c not in PANEL_COLUMNS]
    panel = panel[ordered]
    panel = panel.sort_values(["symbol", "trade_date", "minute_index"]).reset_index(drop=True)

    caliber_events: list[dict] = []
    # 内容寻址缓存固化（每 (endpoint, symbol, date) 一条），并收集口径变更事件。
    if use_cache:
        caliber_events = _seal_content_addressed(cfg, source, available_dates, symbols_norm)

    contract_missing = has_contract(panel)
    meta = _build_meta(cfg, spec, start, end, all_dates, available_dates, missing_dates,
                       uinfo=uinfo, panel=panel, source=source, caliber_events=caliber_events,
                       adj_meta=adj_meta, actions=actions, contract_missing=contract_missing,
                       grid=grid)

    # --- 9) 稳定契约自检 ---
    if contract_missing:
        log.error("面板缺失稳定契约列：%s", contract_missing)
        meta["contract_ok"] = False
    else:
        meta["contract_ok"] = True
    assert contract_missing == [], f"稳定契约不满足，缺列 {contract_missing}"

    if use_cache:
        cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            panel.to_parquet(cache_path, index=False)
            write_json(meta_path, meta)
        except Exception as exc:  # pragma: no cover - 缓存写失败不阻断返回
            log.warning("面板缓存写入失败（忽略）：%s", exc)

    return panel, meta


# ----------------------------------------------------------------------------
# 辅助
# ----------------------------------------------------------------------------


def _default_source(cfg, start: str, end: str) -> DataSource:
    """选默认数据源：优先真实 DB（cfg.data.prefer_db 且 DB 在区间内有数据），否则合成数据。

    使真实分钟数据落库后，``build_panel`` 自动改读 DB，代码路径与合成态完全一致；DB 空时
    无缝回退合成数据，保证离线可跑。显式传入 ``source`` 可绕过本选择。
    """
    from pathlib import Path as _P

    prefer_db = getattr(cfg.data, "prefer_db", True)
    db_dir = getattr(cfg.data, "db_dir", None)
    if prefer_db and db_dir and _P(db_dir).exists():
        try:
            from alphaforge.providers.db.minute_db import MinuteDB
            from alphaforge.providers.db.source import DbMinuteSource

            db = MinuteDB(db_dir)
            st = db.stats()
            if (st.get("n_bars") or 0) > 0:
                # 仅当 DB 在请求区间内确有交易日才用之，否则回退合成（避免空读）
                tds = [d for d in db.trading_days(start, end)] if hasattr(db, "trading_days") else []
                if tds:
                    get_logger("alphaforge.providers.panel").info(
                        "build_panel 数据源：DB（%d bar，区间 %d 交易日）", st.get("n_bars"), len(tds))
                    return DbMinuteSource(db)
        except Exception as e:  # pragma: no cover - DB 不可用时静默回退合成
            get_logger("alphaforge.providers.panel").warning("DB 数据源不可用，回退合成：%s", e)
    if getattr(cfg.data, "synthetic", True):
        return SyntheticUsSource(cfg)
    raise RuntimeError("cfg.data.synthetic=False 且 DB 无数据时须显式传入真实数据源 source。")


def _candidate_or_all(source: DataSource, symbols, spec, dates: list[str]) -> list[str]:
    """读分钟前确定要拉的标的集合：显式给定则归一，否则取全候选。"""
    if symbols is not None:
        return sorted({spec.normalize_symbol(s) for s in symbols})
    if hasattr(source, "universe_candidates"):
        return source.universe_candidates(dates)
    return []


def _universe_cfg_from_app(cfg):
    """把 AppConfig.universe 映射到 UsUniverseConfig（缺失字段用其默认值）。"""
    try:
        from alphaforge.market.us_equity.universe import UsUniverseConfig
        u = cfg.universe
        return UsUniverseConfig(
            min_price=float(getattr(u, "min_price", 5.0)),
            top_liquidity_n=int(getattr(u, "top_liquidity_n", 500)),
            liquidity_lookback_days=int(getattr(u, "liquidity_lookback_days", 20)),
            min_listed_days=int(getattr(u, "min_listed_days", 60)),
            exclude_risk=bool(getattr(u, "exclude_risk", True)),
        )
    except Exception:  # pragma: no cover - 非 US 市场退回 None（用协议默认）
        return None


def _seal_content_addressed(cfg, source, dates, symbols) -> list[dict]:
    """对当次取数做内容寻址固化，返回检测到的口径变更事件（不变量 III）。

    仅固化 daily endpoint 的摘要负载（足以演示口径绑定与口径变更检测，不膨胀缓存）。
    """
    try:
        from alphaforge.providers.registry import ContentAddressedCache
        cache = ContentAddressedCache(cfg.data.cache_dir, replay=False)
        version = source.version_tag() if hasattr(source, "version_tag") else source.kind
        # 仅对前若干 (symbol, date) 固化，控制成本（演示用途）。
        for sym in symbols[:5]:
            for d in dates[:5]:
                raw = source.raw_response_bytes("daily", sym, d) \
                    if hasattr(source, "raw_response_bytes") else f"{sym}|{d}".encode()
                cache.put("daily", sym, d, payload={"symbol": sym, "date": d},
                          raw_bytes=raw, version=version)
        return cache.events_as_dicts()
    except Exception as exc:  # pragma: no cover - 内容寻址固化失败不阻断面板
        log.warning("内容寻址缓存固化失败（忽略）：%s", exc)
        return []


def _build_meta(cfg, spec, start, end, all_dates, available_dates, missing_dates,
                uinfo, panel, source, caliber_events, adj_meta=None, actions=None,
                contract_missing=None, grid=None) -> dict:
    """组装 meta 字典。"""
    if contract_missing is None:
        contract_missing = has_contract(panel)
    n_actions = int(len(actions)) if actions is not None else 0
    return {
        "caliber_version": cfg.caliber_version,
        "reference_doc": getattr(cfg, "reference_doc", ""),
        "market_id": spec.market_id,
        "resolution": str(cfg.data.resolution),
        "range": [start, end],
        "trading_days_in_range": len(all_dates),
        "minute_days_available": len(available_dates),
        "minute_days_missing": len(missing_dates),
        "missing_dates": missing_dates,          # DATA_GAP（无数据的交易日）
        "missing_dates_sample": missing_dates[:30],
        "available_dates_sample": available_dates[:5],
        "universe": uinfo,
        "n_symbols": int(panel["symbol"].nunique()) if len(panel) else 0,
        "n_rows": int(len(panel)),
        "minute_grid": list(grid) if grid is not None else (
            sorted(panel["minute"].unique().tolist()) if len(panel) else []),
        "corp_action": {
            "n_actions": n_actions,
            "actions_version": getattr(actions, "attrs", {}).get("actions_version", "none")
            if actions is not None else "none",
            "adj_meta": adj_meta or {},
        },
        "caliber_change_events": caliber_events,   # 不变量 III：口径变更交 advisor
        "source_kind": getattr(source, "kind", "unknown"),
        "source_pit_level": getattr(source, "pit_level", "unknown"),
        "contract_missing": contract_missing,
        "contract_ok": (contract_missing == []),
    }


def _empty_panel() -> pd.DataFrame:
    """返回带全部 schema 列的空面板（保契约自检不因空表崩溃）。"""
    df = pd.DataFrame({c: pd.Series(dtype="object") for c in PANEL_COLUMNS})
    return df
