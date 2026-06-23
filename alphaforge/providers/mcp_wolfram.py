"""Wolfram 计算适配器（migration.html §05：calc（非数据源），pit-safe，只校验不入面板）。

Wolfram 作期权定价的**第二轨独立核对器**：BS 价格 / 希腊字母用有限差分独立计算，与本地 BS 闭式解 /
供应商 IV·Greeks 交叉校验。差异超阈标 DATA_GAP 交 advisor。

关键定位（与数据源的区别）：

- **不是 DataSource**：不实现 read_minute / read_daily 等，不进面板；仅暴露 calc 接口（``capabilities={calc}``）。
- **pit-safe**：纯计算、无前视；但只验证、永不写入回测面板（结果进 quality 报告）。
- **离线降级**：``mcp_call is None`` 时所有计算返回 ``None`` + note，绝不抛出（不在离线时伪造数值）。

本适配器只调用 Wolfram MCP（注入的 ``mcp_call``）求值，不在本地实现 BS（本地闭式解在 options/pricing/
另有实现）；第二轨的价值正在于独立实现路径。离线时返回 None，交叉校验降级为"仅本地单轨"并标 DATA_GAP。
"""

from __future__ import annotations

from typing import Callable, Optional

from alphaforge.core.utils import get_logger

log = get_logger("alphaforge.providers.mcp_wolfram")

_OFFLINE_NOTE = (
    "Wolfram 第二轨离线（mcp_call=None / 无密钥）：返回 None，交叉校验降级为仅本地单轨，标 DATA_GAP。")


class CalcResult:
    """计算结果包装：携带值、来源、note 与 PIT 安全标记（供 quality 消费）。"""

    def __init__(self, value: Optional[float], note: str, ok: bool) -> None:
        self.value = value
        self.note = note
        self.ok = ok
        self.pit_safe = True  # calc 恒 pit-safe（纯计算）

    def as_dict(self) -> dict:
        return {"value": self.value, "ok": self.ok, "pit_safe": True, "note": self.note}


class WolframCalc:
    """Wolfram 第二轨计算器（BS 价格 / 希腊有限差分独立核对）。

    capabilities = {"calc"}；pit_level = "pit-safe"。只校验，永不进面板。

    用法::

        calc = WolframCalc(mcp_call=host_call)        # 注入 Wolfram MCP 调用
        r = calc.bs_price(S=100, K=100, T=0.5, r=0.03, sigma=0.2, kind="call")
        if r.ok:
            ...  # 与本地闭式解交叉校验，差异超阈标 DATA_GAP
        # 离线：r.value is None, r.ok is False, r.note 说明降级

    Args:
        mcp_call: ``Callable[[str, dict], dict] | None``，``(endpoint, params) -> 响应``。
            通常映射到 Wolfram 的 ``WolframAlpha`` / ``WolframLanguageEvaluator``。
            None 表示离线，所有计算返回 None + note。
        rel_tol: 与第一轨交叉校验的相对差阈值（默认 1%，超阈在 :meth:`cross_check` 标 DATA_GAP）。
    """

    kind: str = "wolfram_calc"
    capabilities: set[str] = {"calc"}
    pit_level: str = "pit-safe"

    def __init__(
        self,
        mcp_call: Optional[Callable[[str, dict], dict]] = None,
        rel_tol: float = 0.01,
    ) -> None:
        self.mcp_call = mcp_call
        self.rel_tol = float(rel_tol)

    def online(self) -> bool:
        return self.mcp_call is not None

    # ------------------------------------------------------------------
    # Wolfram 求值（离线安全）
    # ------------------------------------------------------------------
    def _eval(self, expr: str) -> Optional[float]:
        """经注入的 ``mcp_call`` 求一个 Wolfram Language 标量表达式；离线 / 失败返回 None。绝不抛出。"""
        if self.mcp_call is None:
            return None
        try:
            resp = self.mcp_call("WolframLanguageEvaluator", {"input": expr})
            if not isinstance(resp, dict):
                return None
            # 兼容多种返回形状：{"result": x} / {"output": x} / {"value": x}。
            for key in ("result", "output", "value", "Result"):
                if key in resp:
                    return _to_float(resp[key])
            return None
        except Exception as exc:  # noqa: BLE001
            log.warning("Wolfram 求值失败（标 DATA_GAP）：%s：%s", expr[:60], exc)
            return None

    # ------------------------------------------------------------------
    # BS 价格 / 希腊（第二轨）
    # ------------------------------------------------------------------
    def bs_price(self, S: float, K: float, T: float, r: float, sigma: float,
                 kind: str = "call", q: float = 0.0) -> CalcResult:
        """Black–Scholes 欧式期权价格（Wolfram 独立计算）。离线 → value=None。

        Args:
            S: 标的价。K: 行权价。T: 到期年化时间。r: 无风险利率。sigma: 波动率。
            kind: 'call' | 'put'。q: 连续股息率。
        """
        if not self.online():
            return CalcResult(None, _OFFLINE_NOTE, ok=False)
        cp = "call" if str(kind).lower().startswith("c") else "put"
        # 用 Wolfram FinancialDerivative 独立求值（第二轨，不复用本地闭式解）。
        expr = (f"FinancialDerivative[{{\"European\", \"{cp.capitalize()}\"}}, "
                f"{{\"StrikePrice\" -> {K}, \"Expiration\" -> {T}}}, "
                f"{{\"InterestRate\" -> {r}, \"Volatility\" -> {sigma}, "
                f"\"CurrentPrice\" -> {S}, \"Dividend\" -> {q}}}]")
        val = self._eval(expr)
        if val is None:
            return CalcResult(None, "Wolfram 计算失败 / 离线，标 DATA_GAP", ok=False)
        return CalcResult(val, f"Wolfram 第二轨 BS {cp} 价（pit-safe，仅核对不入面板）", ok=True)

    def greek(self, greek: str, S: float, K: float, T: float, r: float, sigma: float,
              kind: str = "call", q: float = 0.0, h: float = 1e-3) -> CalcResult:
        """希腊字母有限差分（Wolfram 第二轨）。离线 → value=None。

        Args:
            greek: 'delta' | 'gamma' | 'vega' | 'theta' | 'rho'。h: 差分步长。
        """
        g = str(greek).lower()
        if g not in {"delta", "gamma", "vega", "theta", "rho"}:
            return CalcResult(None, f"不支持的希腊字母：{greek}", ok=False)
        if not self.online():
            return CalcResult(None, _OFFLINE_NOTE, ok=False)

        def price(s=S, t=T, sig=sigma, rr=r):
            return self.bs_price(s, K, t, rr, sig, kind=kind, q=q).value

        try:
            if g == "delta":
                up, dn = price(s=S + h), price(s=S - h)
                val = (up - dn) / (2 * h) if up is not None and dn is not None else None
            elif g == "gamma":
                up, mid, dn = price(s=S + h), price(), price(s=S - h)
                val = (up - 2 * mid + dn) / (h * h) if None not in (up, mid, dn) else None
            elif g == "vega":
                up, dn = price(sig=sigma + h), price(sig=sigma - h)
                val = (up - dn) / (2 * h) if up is not None and dn is not None else None
            elif g == "theta":
                up, dn = price(t=max(T - h, 1e-9)), price(t=T + h)
                val = (up - dn) / (2 * h) if up is not None and dn is not None else None
            else:  # rho
                up, dn = price(rr=r + h), price(rr=r - h)
                val = (up - dn) / (2 * h) if up is not None and dn is not None else None
        except Exception as exc:  # noqa: BLE001
            log.warning("Wolfram 希腊有限差分失败（标 DATA_GAP）：%s", exc)
            val = None
        if val is None:
            return CalcResult(None, "Wolfram 希腊计算失败 / 离线，标 DATA_GAP", ok=False)
        return CalcResult(val, f"Wolfram 第二轨 {g} 有限差分（pit-safe，仅核对）", ok=True)

    # ------------------------------------------------------------------
    # 交叉校验（第一轨 vs Wolfram 第二轨）
    # ------------------------------------------------------------------
    def cross_check(self, local_value: float, second_track: CalcResult, label: str = "") -> dict:
        """与第一轨（本地闭式解 / 供应商）交叉校验。差异超阈标 DATA_GAP 交 advisor。

        Args:
            local_value: 第一轨值（本地 BS / 供应商）。
            second_track: :meth:`bs_price` / :meth:`greek` 的返回。
            label: 标识（如 'SPY_C_400 delta'）。

        Returns:
            ``{label, consistent, status, local, wolfram, rel_diff, threshold, note}``。
            Wolfram 离线时 ``status='DATA_GAP'``（仅本地单轨，未交叉校验）。
        """
        if not second_track.ok or second_track.value is None:
            return {"label": label, "consistent": None, "status": "DATA_GAP",
                    "local": local_value, "wolfram": None, "rel_diff": None,
                    "threshold": self.rel_tol,
                    "note": "Wolfram 第二轨不可用（离线 / 失败），仅本地单轨，未交叉校验，标 DATA_GAP。"}
        denom = abs(local_value) if abs(local_value) > 1e-9 else 1e-9
        rel = abs(local_value - second_track.value) / denom
        consistent = rel <= self.rel_tol
        return {
            "label": label, "consistent": consistent,
            "status": "ok" if consistent else "DATA_GAP",
            "local": local_value, "wolfram": second_track.value,
            "rel_diff": round(rel, 6), "threshold": self.rel_tol,
            "note": ("两轨一致（pit-safe 核对，结果仅进 quality 不入面板）" if consistent
                     else f"两轨差异 {rel:.4f} 超阈 {self.rel_tol}，标 DATA_GAP 交 advisor"),
        }


def _to_float(v) -> Optional[float]:
    try:
        return float(v)
    except (ValueError, TypeError):
        return None
