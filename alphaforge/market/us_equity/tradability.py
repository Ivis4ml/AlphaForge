"""美股可交易性：LULD + 全市场熔断归约到 buy_ok/sell_ok/is_tradable（migration.html §09.1）。

口径：
- is_zero_volume = volume <= 0。
- LULD reference = 每 (symbol, trade_date) 内 close 的 trailing 滚动均价（窗 = luld_band_minutes），
  shift(1) 保 PIT（不含当前 bar，避免用当期价定当期带）。limit_up = ref*(1+band)、
  limit_down = ref*(1-band)。is_limit_up = high>=limit_up；is_limit_down = low<=limit_down。
- LULD pause 启发式（简化）：触及带且该 bar 一字（high==low）视为封停（sustained touch）。
- 全市场熔断：ctx['halt_windows'] 提供 (trade_date, start_min, end_min) 区间，命中即 circuit_breaker。
- halt_reason ∈ {luld, circuit_breaker, zero_volume, ""}。优先级：circuit_breaker > luld > zero_volume。
- valid = close 有效 & 有量 & 未 halt；buy_ok / sell_ok 再分别受上 / 下带封停约束。

向量化、对缺失可选列稳健（缺 high/low/amount 时合理回填）。良性合成数据近乎全部可交易。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from alphaforge.market.spec import TradabilityModel


@dataclass(frozen=True)
class UsTradabilityConfig:
    """LULD / 熔断参数（默认值为合理近似，可由 ctx['tradability_cfg'] 覆盖）。

    Attributes:
        luld_band_pct: LULD 带宽百分比（默认 0.05；真实 LULD 按 tier / 价位 / 时段动态，此处单档近似）。
        luld_band_minutes: reference 滚动均价窗长（bar 数，默认 5）。
        require_one_word_pause: 是否仅在一字 bar（high==low）触带时判 LULD pause（默认 True）。
        price_eps: 价格比较容差。
    """

    luld_band_pct: float = 0.05
    luld_band_minutes: int = 5
    require_one_word_pause: bool = True
    price_eps: float = 1e-9


class UsTradability(TradabilityModel):
    """美股 LULD + 熔断可交易性模型。"""

    def attach_flags(self, panel: pd.DataFrame, ctx: dict | None = None) -> pd.DataFrame:
        ctx = ctx or {}
        cfg = ctx.get("tradability_cfg") or UsTradabilityConfig()
        p = panel
        n = len(p)
        if n == 0:
            # 空面板也补齐列，保契约。
            for col in ("limit_up", "limit_down"):
                p[col] = pd.Series(dtype="float64")
            for col in ("is_limit_up", "is_limit_down", "is_zero_volume",
                        "halt_flag", "is_tradable", "buy_ok", "sell_ok"):
                p[col] = pd.Series(dtype="bool")
            p["halt_reason"] = pd.Series(dtype="object")
            return p

        # --- 稳健取列：缺 high/low 用 close 兜底，缺 volume 视为有量 ---
        close = pd.to_numeric(p["close"], errors="coerce")
        high = pd.to_numeric(p["high"], errors="coerce") if "high" in p.columns else close
        low = pd.to_numeric(p["low"], errors="coerce") if "low" in p.columns else close
        high = high.fillna(close)
        low = low.fillna(close)
        if "volume" in p.columns:
            volume = pd.to_numeric(p["volume"], errors="coerce").fillna(0.0)
        else:
            volume = pd.Series(1.0, index=p.index)

        p["is_zero_volume"] = (volume <= 0)

        # --- LULD reference：每 (symbol, trade_date) trailing 滚动均价，shift(1) 保 PIT ---
        win = max(1, int(cfg.luld_band_minutes))
        grp_keys = [c for c in ("symbol", "trade_date") if c in p.columns]
        if grp_keys:
            grouped = close.groupby([p[k] for k in grp_keys], sort=False)
            ref = grouped.transform(
                lambda s: s.rolling(window=win, min_periods=1).mean().shift(1)
            )
            # 每组首 bar 无前值，回退到当根 close 作 reference（不会误触带）。
            ref = ref.fillna(close)
        else:
            ref = close.rolling(window=win, min_periods=1).mean().shift(1).fillna(close)

        band = float(cfg.luld_band_pct)
        eps = float(cfg.price_eps)
        limit_up = ref * (1.0 + band)
        limit_down = ref * (1.0 - band)
        p["limit_up"] = limit_up
        p["limit_down"] = limit_down

        valid_ref = ref.notna() & (ref > 0)
        p["is_limit_up"] = valid_ref & (high >= limit_up - eps)
        p["is_limit_down"] = valid_ref & (low <= limit_down + eps)

        # --- LULD pause 启发式：一字 bar 触带视为封停 ---
        one_word = (high - low).abs() <= (np.maximum(close.abs(), 1.0) * 1e-6 + eps)
        if cfg.require_one_word_pause:
            luld_pause = (p["is_limit_up"] | p["is_limit_down"]) & one_word
        else:
            luld_pause = p["is_limit_up"] | p["is_limit_down"]

        # --- 全市场熔断：ctx['halt_windows'] = [(trade_date, start_min, end_min), ...] ---
        cb = pd.Series(False, index=p.index)
        halt_windows = ctx.get("halt_windows") or []
        if halt_windows and "trade_date" in p.columns and "minute" in p.columns:
            td = p["trade_date"].astype(str)
            mn = p["minute"].astype(str)
            for window in halt_windows:
                try:
                    w_date, w_start, w_end = window
                except (TypeError, ValueError):
                    continue
                hit = (td == str(w_date)) & (mn >= str(w_start)) & (mn <= str(w_end))
                cb = cb | hit

        # --- halt 与原因（优先级 circuit_breaker > luld > zero_volume） ---
        p["halt_flag"] = cb | luld_pause
        reason = np.where(
            cb, "circuit_breaker",
            np.where(luld_pause, "luld",
                     np.where(p["is_zero_volume"].to_numpy(), "zero_volume", "")),
        )
        p["halt_reason"] = reason

        # --- 归约到 buy_ok / sell_ok / is_tradable ---
        valid = close.notna() & (close > 0) & ~p["is_zero_volume"] & ~p["halt_flag"]
        p["is_tradable"] = valid
        # 上带封停禁买；下带封停禁卖（即便未触发整体 halt，也按方向约束）。
        p["buy_ok"] = valid & ~(p["is_limit_up"] & luld_pause)
        p["sell_ok"] = valid & ~(p["is_limit_down"] & luld_pause)
        return p
