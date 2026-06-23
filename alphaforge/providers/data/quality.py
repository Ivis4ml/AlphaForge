"""美股数据清洗质量报告（MIGRATION_PLAN_US.md §4.2；结构移植自 A 股 ``mfa/data/quality.py``）。

移植对照：
- 保留 ``_check`` 辅助 + ``invert`` 反转标志（value<=threshold 通过；invert=False 时 value>=threshold）。
- A 股专有的 ``is_sealed_up`` / ``is_sealed_down`` 封板检查改为 ``halt_reason`` 计数（luld /
  circuit_breaker / zero_volume），美股以 LULD + 熔断归约可交易性，不存在一字封板概念。
- 阈值改 US 口径：零成交分钟更严（活跃美股多数 bar 有量）、LULD 触发设硬阈、复权跳变沿用。

每项检查输出 name / value / threshold / severity(hard|soft) / pass / note。
overall ok = 所有 hard 项通过。soft 项仅告警，不阻断。
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def quality_report(panel: pd.DataFrame, meta: dict | None = None) -> dict:
    """对面板逐项做美股数据清洗校验，返回可监控的异常率报告。

    Args:
        panel: build_panel 产出的稳定契约面板。
        meta: build_panel 产出的 meta（提供 minute_grid / missing_dates / corp_action 等）。

    Returns:
        {n_rows, n_symbols, n_days, grid_size, checks: [...], ok: bool, ...}。
    """
    meta = meta or {}
    n = len(panel)
    if n == 0:
        return {"n_rows": 0, "n_symbols": 0, "n_days": 0, "checks": [], "ok": False,
                "note": "空面板"}

    bars_per_day = panel.groupby(["symbol", "trade_date"]).size()
    grid_size = len(meta.get("minute_grid", []))
    if not grid_size:
        grid_size = int(bars_per_day.mode().iloc[0]) if not bars_per_day.empty else 0

    halt_reason = panel["halt_reason"].astype(str) if "halt_reason" in panel.columns \
        else pd.Series([""] * n, index=panel.index)

    checks = [
        # 零成交 bar 占比（美股活跃标的多数 bar 有量；软阈 ~0.20）。
        _check("零成交分钟占比", _frac(panel.get("is_zero_volume")), 0.20,
               "量额类因子窗口内零成交超阈值置空（§4.2）"),
        # 缺公司行动占比：adj_factor==1.0 的占比（无复权事件覆盖）。软阈。
        _check("缺复权(adj_factor=1)占比", float((_num(panel, "adj_factor") == 1.0).mean()), 0.95,
               "adj_factor 全为 1.0 说明事件集缺失（DATA_GAP）；占比偏高需核查公司行动源"),
        # 缺前收盘占比：prev_close_raw 缺失则当日无限价 / 熔断基准。软阈。
        _check("缺前收盘占比", float(_num(panel, "prev_close_raw").isna().mean()), 0.10,
               "prev_close_raw 缺失则无 LULD reference / 熔断基准（首日天然缺）"),
        # LULD 触发占比：硬阈 <0.01（合成良性数据应几乎不触带）。
        _check("LULD触发分钟占比", float((halt_reason == "luld").mean()), 0.01,
               "LULD pause 触发率；硬阈（§4.2，正常市况应极低）", severity="hard"),
        # 价格非正占比：硬阈（价格异常必须剔除）。
        _check("价格非正占比", float((_num(panel, "close") <= 0).mean()), 0.001,
               "close<=0 为异常数据，必须剔除", severity="hard"),
        # 不可成交分钟占比（停牌 / 零成交 / halt 合计）。软阈。
        _check("不可成交分钟占比", float((~_bool(panel, "is_tradable")).mean()), 0.35,
               "is_tradable=False 合计（zero_volume / luld / circuit_breaker）"),
        # bar 数偏离网格的股票日占比（缺包 / 部分交易 / 半日）。软阈。
        _check("bar数偏离网格的股票日占比",
               float((bars_per_day != grid_size).mean()) if grid_size else 0.0, 0.30,
               f"每股每日应有 {grid_size} 根 bar；偏离=半日/缺包/DATA_GAP"),
    ]

    # 日内逐 bar 价格跳变 > X%（相邻 bar close 收益绝对值，软阈）。
    jump_intraday = _intraday_jump_rate(panel, pct=0.10)
    checks.append(_check("日内逐bar跳变>10%占比", jump_intraday, 0.01,
                         "相邻 bar 收益异常跳变（坏 tick / 拆股未除权），软阈"))

    # 熔断（circuit_breaker）触发占比（硬阈，正常应为 0）。
    checks.append(_check("熔断触发分钟占比", float((halt_reason == "circuit_breaker").mean()), 0.005,
                         "全市场熔断触发率（§4.2，正常市况应为 0）", severity="hard"))

    # 跨日复权跳变 > 20% 占比（复权断点，硬阈）。
    adj_jump = _adj_jump_rate(panel)
    checks.append(_check("跨日复权跳变>20%占比", adj_jump, 0.02,
                         "相邻交易日 close_adj 跳变异常 = 复权断点（§4.2）", severity="hard"))

    # 多交易所分布统计（软项，非通过制；记录 exchange 分布以供数据分桶审计）。
    exch_stats = _exchange_separation(panel)

    ok = all(c["pass"] for c in checks if c["severity"] == "hard")
    return {
        "n_rows": n,
        "n_symbols": int(panel["symbol"].nunique()),
        "n_days": int(panel["trade_date"].nunique()),
        "grid_size": grid_size,
        "minute_days_missing": meta.get("minute_days_missing", 0),
        "missing_dates_sample": meta.get("missing_dates_sample", []),
        "halt_reason_counts": _halt_reason_counts(halt_reason),
        "exchange_separation": exch_stats,
        "caliber_change_events": meta.get("caliber_change_events", []),
        "checks": checks,
        "ok": bool(ok),
    }


def _check(name: str, value: float, threshold: float, note: str,
           invert: bool = True, severity: str = "soft") -> dict:
    """单项检查：invert=True 时 value<=threshold 通过；invert=False 时 value>=threshold 通过。"""
    value = float(value) if value == value else 0.0  # NaN → 0
    passed = (value <= threshold) if invert else (value >= threshold)
    return {
        "name": name,
        "value": round(float(value), 6),
        "threshold": threshold,
        "pass": bool(passed),
        "severity": severity,
        "note": note,
    }


def _num(panel: pd.DataFrame, col: str) -> pd.Series:
    if col not in panel.columns:
        return pd.Series([np.nan] * len(panel), index=panel.index)
    return pd.to_numeric(panel[col], errors="coerce")


def _bool(panel: pd.DataFrame, col: str) -> pd.Series:
    if col not in panel.columns:
        return pd.Series([False] * len(panel), index=panel.index)
    return panel[col].astype(bool)


def _frac(series) -> float:
    if series is None:
        return 0.0
    return float(pd.Series(series).astype(bool).mean())


def _halt_reason_counts(halt_reason: pd.Series) -> dict:
    """halt_reason 计数（替代 A 股 is_sealed_up/down）。"""
    counts = halt_reason.value_counts().to_dict()
    return {str(k if k else "ok"): int(v) for k, v in counts.items()}


def _exchange_separation(panel: pd.DataFrame) -> dict:
    """多交易所分布统计（行数 / 标的数按 exchange 分组）。"""
    if "exchange" not in panel.columns:
        return {}
    by = panel.groupby("exchange")
    rows = by.size().to_dict()
    syms = by["symbol"].nunique().to_dict()
    return {str(k): {"n_rows": int(rows.get(k, 0)), "n_symbols": int(syms.get(k, 0))}
            for k in rows}


def _intraday_jump_rate(panel: pd.DataFrame, pct: float = 0.10) -> float:
    """日内相邻 bar close 收益绝对值 > pct 的占比（每股每日内计算，跨日断开）。"""
    if "close" not in panel.columns:
        return 0.0
    p = panel.sort_values(["symbol", "trade_date", "minute_index"])
    close = pd.to_numeric(p["close"], errors="coerce")
    ret = close.groupby([p["symbol"], p["trade_date"]], sort=False).pct_change()
    return float((ret.abs() > pct).mean())


def _adj_jump_rate(panel: pd.DataFrame) -> float:
    """跨日复权跳变率：每股每日末 bar 的 close_adj，相邻日收益绝对值 > 20% 占比。"""
    if "close_adj" not in panel.columns:
        return 0.0
    last = (panel.sort_values(["symbol", "trade_date", "minute_index"])
            .groupby(["symbol", "trade_date"]).tail(1))
    last = last.sort_values(["symbol", "trade_date"])
    ret = last.groupby("symbol", sort=False)["close_adj"].pct_change()
    return float((ret.abs() > 0.20).mean())
