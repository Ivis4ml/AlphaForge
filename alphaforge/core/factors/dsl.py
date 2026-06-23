"""因子 DSL 与 action space（技术规格 §13）。

Agent 用一组受限算子组合出新因子表达式（JSON 规格），由本模块安全求值为面板上的 Series。
不使用 eval；只允许白名单算子与基信号，杜绝任意代码执行与未来函数。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from alphaforge.core.factors import library as L
from alphaforge.core.utils import safe_div

# 基信号：name -> 生成函数（只用历史/当前分钟信息）
BASE_SIGNALS: dict[str, Any] = {
    "close_adj": lambda df: df["close_adj"],
    "amount": lambda df: df["amount"],
    "volume": lambda df: df["volume"],
    "vwap_adj": lambda df: df["vwap_adj"],
    "log_ret": lambda df: L.log_return(df),
    "close_pos": lambda df: L.close_position(df),
    "upper_shadow": lambda df: L.upper_shadow(df),
    "lower_shadow": lambda df: L.lower_shadow(df),
}

# 参数化基信号：name 形如 ret_20 / vol_20 / amt_surge_20
def _param_signal(name: str, df: pd.DataFrame) -> pd.Series | None:
    if "_" not in name:
        return None
    head, _, tail = name.rpartition("_")
    if not tail.isdigit():
        return None
    w = int(tail)
    if head == "ret":
        return L.ret(df, w)
    if head == "vol":
        return L.roll(df, L.log_return(df), w, "std")
    if head == "amt_surge":
        return safe_div(df["amount"], L.roll(df, df["amount"], w, "mean")) - 1
    if head == "path_eff":
        return safe_div(L.ret(df, w).abs(), L.roll(df, L.log_return(df).abs(), w, "sum"))
    if head == "skew":   # 收益滚动偏度（彩票偏好/不对称）
        return L.roll(df, L.log_return(df), w, "skew")
    if head == "rng":    # 滚动平均振幅 (high-low)/close（波动/不确定性）
        return L.roll(df, safe_div(df["high"] - df["low"], df["close"]), w, "mean")
    return None


# 一元/二元算子（白名单）
UNARY = {
    "neg": lambda s: -s,
    "abs": lambda s: s.abs(),
    "sign": lambda s: np.sign(s),
    "rank_cs": None,   # 横截面 rank，需 df 上下文，特殊处理
    "zscore_cs": None,  # 横截面标准化，特殊处理
}
BINARY = {
    "add": lambda a, b: a + b,
    "sub": lambda a, b: a - b,
    "mul": lambda a, b: a * b,
    "div": lambda a, b: safe_div(a, b),
}

ACTION_SPACE = {
    "base_signals": list(BASE_SIGNALS.keys()),
    "param_signals": ["ret_W", "vol_W", "amt_surge_W", "path_eff_W", "skew_W", "rng_W (W=5/10/20/30/60)"],
    "unary": list(UNARY.keys()) + ["resid_cs(对市值/流动性代理截面正交化)"],
    "binary": list(BINARY.keys()) + ["rankdiff(两信号横截面分位之差)"],
    "rolling_ops": ["mean", "std", "sum", "skew"],
    "note": "组合规则：基信号→可选 rolling→可选一元→二元/rankdiff 组合；横截面 rank_cs/zscore_cs/resid_cs 收尾。严禁未来函数。",
}


def evaluate(spec: Any, df: pd.DataFrame) -> pd.Series:
    """递归求值因子表达式。

    spec 形式：
      - str: 基信号名 / 参数化信号名（"ret_20"）
      - {"op": "<unary>", "arg": <spec>}
      - {"op": "<binary>", "args": [<spec>, <spec>]}
      - {"op": "roll", "arg": <spec>, "window": int, "agg": "mean|std|sum|skew"}
      - {"op": "rank_cs"|"zscore_cs", "arg": <spec>}
      - {"const": float}
    """
    if isinstance(spec, (int, float)):
        return pd.Series(float(spec), index=df.index)
    if isinstance(spec, str):
        if spec in BASE_SIGNALS:
            return pd.to_numeric(BASE_SIGNALS[spec](df), errors="coerce")
        sig = _param_signal(spec, df)
        if sig is not None:
            return pd.to_numeric(sig, errors="coerce")
        raise ValueError(f"未知基信号: {spec}")
    if isinstance(spec, dict):
        if "const" in spec:
            return pd.Series(float(spec["const"]), index=df.index)
        if "signal" in spec and "op" not in spec:  # LLM 常用 {"signal": "ret_20"} 包裹
            return evaluate(spec["signal"], df)
        op = spec.get("op")
        if op == "roll":
            s = evaluate(_arg(spec), df)
            return L.roll(df, s, int(spec["window"]), spec.get("agg", "mean"))
        if op == "rank_cs":
            s = evaluate(_arg(spec), df)
            return s.groupby([df["trade_date"], df["minute"]], sort=False).rank(pct=True)
        if op == "zscore_cs":
            from alphaforge.core.factors.normalize import standardize_cross_section

            tmp = df.assign(_v=evaluate(_arg(spec), df))
            return standardize_cross_section(tmp, "_v")
        if op == "resid_cs":   # 截面残差：对 size/liquidity 代理回归取残差（正交化，M-3）
            from alphaforge.core.factors.normalize import neutralize

            tmp = df.assign(_y=pd.to_numeric(evaluate(_arg(spec), df), errors="coerce"),
                            _a=np.log1p(df["amount"].clip(lower=0)), _b=np.log1p(df["volume"].clip(lower=0)))
            return neutralize(tmp, "_y", ["_a", "_b"])
        if op == "rankdiff":   # 两信号横截面分位之差（对噪声稳健的非线性组合，M-3）
            args = spec.get("args") or []
            if len(args) != 2:
                raise ValueError("rankdiff 需要 2 个参数")
            a = evaluate(args[0], df).groupby([df["trade_date"], df["minute"]], sort=False).rank(pct=True)
            b = evaluate(args[1], df).groupby([df["trade_date"], df["minute"]], sort=False).rank(pct=True)
            return a - b
        if op in UNARY and UNARY[op] is not None:
            return UNARY[op](evaluate(_arg(spec), df))
        if op in BINARY:
            args = spec.get("args") or []
            if len(args) != 2:
                raise ValueError(f"二元算子 {op} 需要 2 个参数")
            a, b = evaluate(args[0], df), evaluate(args[1], df)
            return BINARY[op](a, b)
        raise ValueError(f"未知算子: {op}")
    raise ValueError(f"非法 spec: {spec!r}")


def _arg(spec: dict):
    """取一元/滚动/截面算子的操作数：兼容 arg / args[0] / signal / operand / input / x（LLM 输出漂移）。"""
    if "arg" in spec:
        return spec["arg"]
    args = spec.get("args")
    if isinstance(args, list) and args:
        return args[0]
    for k in ("signal", "operand", "input", "x"):
        if k in spec:
            return spec[k]
    raise ValueError(f"算子缺少参数: {spec}")


def describe(spec: Any) -> str:
    """把 spec 渲染成可读公式串（用于因子元信息 formula 字段）。永不抛错。"""
    try:
        return _describe_impl(spec)
    except Exception:  # noqa: BLE001 — describe 仅用于展示，畸形 spec 给安全回退而非崩溃
        if isinstance(spec, dict):
            return str(spec.get("op") or "expr")
        return "expr"


def _describe_impl(spec: Any) -> str:
    if isinstance(spec, (int, float)):
        return str(spec)
    if isinstance(spec, str):
        return spec
    if isinstance(spec, dict):
        if "const" in spec:
            return str(spec["const"])
        if "signal" in spec and "op" not in spec:
            return _describe_impl(spec["signal"])
        op = spec.get("op")
        if op == "roll":
            return f"roll_{spec.get('agg','mean')}({_describe_impl(_arg(spec))},{spec.get('window')})"
        if op in ("rank_cs", "zscore_cs", "resid_cs") or (op in UNARY):
            return f"{op}({_describe_impl(_arg(spec))})"
        if op in BINARY or op == "rankdiff":
            args = spec.get("args") or []
            return f"{op}(" + ",".join(_describe_impl(a) for a in args) + ")"
    return repr(spec)
