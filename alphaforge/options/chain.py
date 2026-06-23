"""期权链契约占位（migration.html §09.2）。

OptionContract / OptionQuote 是期权层的最小数据契约，首轮仅预留 schema，供 ``option_chain_ref``
列引用。希腊 / IV 的真实计算（pricing.py）与因子（factors.py）排 P0-4，本轮不实现，避免拖慢
真实现货回放。供应商 IV / Greeks 一律标「模型回算值」（migration.html §05 模型维前视）。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class OptionContract:
    """单个期权合约的不可变标识（OCC 风格）。"""

    occ_symbol: str             # OCC 标准合约符号
    underlying: str             # 标的 ticker
    expiry: str                 # 到期日 YYYY-MM-DD
    strike: float               # 行权价
    cp_flag: str                # "C" call / "P" put
    style: str = "american"     # american | european
    multiplier: int = 100       # 合约乘数

    @property
    def dte_label(self) -> str:
        return f"{self.underlying}_{self.expiry}_{self.strike}{self.cp_flag}"


@dataclass(frozen=True)
class OptionQuote:
    """期权报价 + 派生量（强制 PIT；供应商 iv/greeks 为模型回算值）。"""

    contract: OptionContract
    as_of: str                  # 报价时刻 ISO（PIT）
    available_time: str         # 信息可得时刻（PIT 过滤用）
    bid: float | None = None
    ask: float | None = None
    last: float | None = None
    # 派生量（供应商提供或本地 BS 反解；标模型回算）
    iv: float | None = None
    delta: float | None = None
    gamma: float | None = None
    vega: float | None = None
    theta: float | None = None
    moneyness: float | None = None
    dte: int | None = None
    pit_class: str = "needs-care"   # historical | needs-care | live-only
    model_recomputed: bool = True   # 供应商 IV/Greeks 为当前模型回算，非历史真实可得
    meta: dict = field(default_factory=dict)
