"""市场无关面板列契约（migration.html §07）。

核心判断：下游消费者（回测、因子库、治理）只依赖一组稳定的面板列语义，不直接依赖
具体市场规则。因此市场差异在 ``build_panel`` 阶段被吸收，core 对市场保持无关。

迁移自 A 股 ``mfa/data/schema.py``，按 migration.html §07 泛化：
- 剥离 A 股专有列：``is_st`` / ``board`` / ``is_sealed_up`` / ``is_sealed_down``。
- 泛化为：``risk_flag`` / ``exchange`` / ``halt_flag`` + ``halt_reason``。
- 新增：``rth_flag``（regular trading hours）/ ``position_side`` / ``option_chain_ref``。

稳定列契约（core 与 market 的边界，下游只依赖这些语义）::

    close_adj · buy_ok · sell_ok · is_tradable · session_bucket · direction · 前向价 ·
    卖出锚点（由 calendar.settlement_anchor 提供，取代 A 股隐式 next_map）

涨跌停封板与 LULD / 熔断都归约到 ``buy_ok`` / ``sell_ok`` / ``is_tradable``，停牌原因记
``halt_reason``。买卖时点 / 复权 / 限价规则由各 MarketSpec 在 build_panel 注入。
"""

from __future__ import annotations

# 最小输入 schema（真实数据解析后）。symbol 为市场原生标识（美股 ticker / A 股 6 位码）。
PANEL_CORE: tuple[str, ...] = (
    "trade_date",   # YYYY-MM-DD
    "minute",       # HH:MM（bar 收盘时间戳 = 区间结束）
    "symbol",       # 市场原生标识，经 spec.normalize_symbol 归一
    "open", "high", "low", "close",   # 未复权 OHLC
    "volume",       # 成交股数
    "amount",       # 成交额（计价货币）
)

# 派生 / 治理列（市场无关语义；具体填充逻辑由 market 适配层在 build_panel 注入）。
PANEL_DERIVED: tuple[str, ...] = (
    # 价格口径
    "vwap",            # amount / volume（未复权）
    "adj_factor",      # 复权因子（CorporateActionModel 由 split/div 累乘自算）
    "close_adj",       # close × adj_factor（收益基准）
    "vwap_adj",        # vwap × adj_factor
    "prev_close_raw",  # 前一日收盘（未复权，限价 / 熔断基准）
    # 可交易性（涨跌停封板 / LULD / 熔断统一归约到这里）
    "limit_up",        # 当日上沿参考价（A 股涨停 / 美股 LULD 上带），无则 NaN
    "limit_down",      # 当日下沿参考价
    "is_limit_up",     # 触及上沿
    "is_limit_down",   # 触及下沿
    "is_tradable",     # 价格有效 & 有成交量 & 未被 halt
    "buy_ok",          # is_tradable & 可买（上沿封板 / 暂停时为 False）
    "sell_ok",         # is_tradable & 可卖（下沿封板 / 暂停时为 False）
    "is_zero_volume",  # volume <= 0
    "halt_flag",       # 是否处于停牌 / 暂停（LULD pause / circuit breaker / 一字封板）
    "halt_reason",     # 停牌原因：luld | circuit_breaker | limit_seal | zero_volume | ""
    # 时段
    "minute_index",    # 当日分钟序号（按排序后的 minute 网格）
    "session_bucket",  # 时段桶名（market.calendar 定义）
    "rth_flag",        # regular trading hours（盘前 / 盘后为 False）
    # 标的属性（泛化自 A 股 is_st / board）
    "exchange",        # 交易所（NYSE / NASDAQ / SSE / SZSE …）
    "risk_flag",       # 风险标记（破产风险 / 上市首日 / 低价股 / ST …），bool
    "name",            # 标的名称
    # 多空 + 期权占位（migration.html §10 / §09.2；期权层并行子系统）
    "position_side",   # 方向占位：+1 long / -1 short / 0 中性（默认 0，由策略写入）
    "option_chain_ref",  # 关联期权链引用（期权层占位，默认 ""）
)

PANEL_COLUMNS: tuple[str, ...] = PANEL_CORE + PANEL_DERIVED

# 稳定列契约：下游（backtest / governance / factors）只允许依赖这些语义列。
STABLE_CONTRACT: tuple[str, ...] = (
    "trade_date", "minute", "symbol",
    "close_adj", "vwap_adj",
    "buy_ok", "sell_ok", "is_tradable",
    "session_bucket", "minute_index", "rth_flag",
)


def has_contract(panel) -> list[str]:
    """返回面板缺失的稳定契约列（空列表表示满足契约）。供 build_panel 自检与 quality 用。"""
    cols = set(panel.columns)
    return [c for c in STABLE_CONTRACT if c not in cols]


# "." 后缀仅当命中此白名单才视为交易所后缀剥离（AAPL.US / AAPL.O / IBM.N / MSFT.OQ）。
# 白名单之外的 "." 后缀是标的自身的一部分，必须保留：类别股（BRK.A / BF.B）、
# SPAC 单位（AAC.U）、权证（ACHR.WS）、优先股（BAC.PR.A）等在 Polygon/massive 源中即为原生 ticker。
_EXCHANGE_DOT_SUFFIXES = frozenset({"US", "O", "N", "OQ"})


def default_normalize_symbol(raw: str) -> str:
    """默认符号归一（美股风格）：去空白、大写、去交易所后缀。

    仅剥离两类后缀：``:`` 后缀（AAPL:NASDAQ）与白名单内的 ``.`` 后缀（AAPL.US / AAPL.O）。
    其余 ``.`` 后缀（BRK.A、AAC.U、ACHR.WS 等类别股 / 单位 / 权证）为标的原生标识，保留不动，
    否则会把 BRK.A 与 BRK.B 并成同一标的、把权证并进正股。

    A 股等需要不同规则的市场在各自 MarketSpec.normalize_symbol 覆盖（如 zfill(6)）。
    这是 ``zfill(6)`` 在 A 股代码中单点收敛后的市场无关默认实现。
    """
    s = str(raw).strip().upper()
    if ":" in s:
        head = s.split(":", 1)[0]
        if head:
            s = head
    if "." in s:
        head, tail = s.rsplit(".", 1)
        if head and tail in _EXCHANGE_DOT_SUFFIXES:
            s = head
    return s
