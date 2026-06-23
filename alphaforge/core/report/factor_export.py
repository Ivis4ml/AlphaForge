"""因子产出（对外交付物）：把本次运行找到的因子整理成可记录、可解释、可执行、可对接的交付。

产物结构（factor_export 工件）：
- single_factors / grpo_combos / mcts_combos：每个因子一张卡（身份、经济机制、公式、方向、指标、门控）。
- 每张卡带一段完整可运行的 Python 函数（自包含 kernel + 该因子的真实计算表达式，表达式经 AST 从因子库
  忠实提取，与引擎计算一致，非人工转写）。
- module_code：一个自包含 Python 模块字符串（kernel 基元 + 截面标准化 + 组合合成 + 全部交付因子函数 +
  select_top + 注册表 + agent 适配示例），可整文件下载直接执行，无需安装本项目。
- manifest：对外对接清单，每个因子给出可调用规格（输入列、方向、选股分位、调用方式、信号语义），
  并附 Agentic 交易系统的接入示例（如何用某因子得到"今日选股"）。

诚实约束：表达式忠实提取自 alphaforge.core.factors.library（AST，非臆造）；指标取自既有产物；不放宽门控、不造数。
"""

from __future__ import annotations

import ast
import copy
import inspect
import re
import sys
from pathlib import Path
from typing import Any

from alphaforge.core import utils as _utils
from alphaforge.core.factors import library as _lib
from alphaforge.core.factors import normalize as _norm
from alphaforge.core.factors.registry import FactorRegistry


def _module_source(mod) -> str:
    """模块源码。打包形态（PyInstaller）inspect 取不到源码时，按模块 ``__file__`` 直接读 .py。"""
    try:
        return inspect.getsource(mod)
    except (OSError, TypeError):
        mod_file = getattr(mod, "__file__", None)
        if mod_file:
            return Path(mod_file).read_text(encoding="utf-8")
        raise OSError(f"无法定位模块 {getattr(mod, '__name__', mod)} 源码")


def _func_source(func) -> str:
    """命名函数源码。inspect 取不到时，从其模块源码按函数名 AST 切片（顶层定义）还原。"""
    try:
        return inspect.getsource(func)
    except (OSError, TypeError):
        mod = sys.modules.get(func.__module__)
        if mod is None:
            raise OSError(f"模块 {func.__module__} 不在 sys.modules，无法还原 {func.__name__} 源码")
        src = _module_source(mod)
        tree = ast.parse(src)
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func.__name__:
                seg = ast.get_source_segment(src, node)
                if seg:
                    return seg
        raise OSError(f"未能从源码定位函数 {func.__name__}")

# 因子库里组合搜索复用的 kernel 基元（命名函数，可 getsource 忠实内联）
_KERNEL_FUNCS = ["_g", "log_return", "ret", "_roll_min_periods", "roll", "roll_corr",
                 "close_position", "upper_shadow", "lower_shadow"]
_NORM_FUNCS = ["winsorize_mad", "robust_z", "_standardize_one", "standardize_cross_section"]
_CAT_CN = {
    "short_reversal": "短期反转", "short_momentum": "短期动量", "volume_price_structure": "量价结构",
    "volatility_path": "波动与路径", "liquidity_shock": "流动性冲击", "money_flow": "资金流",
    "stability": "稳定性", "distribution": "分布",
}


# ───────────────────────── 忠实提取因子表达式（AST）─────────────────────────
class _Subst(ast.NodeTransformer):
    """把循环变量/ lambda 默认参数名替换为其具体值（如 w -> 5），得到具体因子的纯表达式。"""

    def __init__(self, mapping: dict[str, Any]) -> None:
        self.mapping = mapping

    def visit_Name(self, node: ast.Name):  # noqa: N802
        if node.id in self.mapping:
            return ast.copy_location(ast.Constant(self.mapping[node.id]), node)
        return node


def _eval_node(node: ast.AST, ctx: dict[str, Any]) -> Any:
    return eval(compile(ast.Expression(node), "<factor_export>", "eval"), {}, dict(ctx))  # noqa: S307 受控库源


def factor_expressions() -> dict[str, str]:
    """从 alphaforge.core.factors.library 的 build_default_registry 忠实提取 {factor_id: python 表达式}。

    展开 for 循环、把 lambda 默认参数(如 w=w)代入为具体值，再 ast.unparse 还原纯表达式。
    """
    tree = ast.parse(_module_source(_lib))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "build_default_registry")
    out: dict[str, str] = {}

    def walk(stmts: list[ast.stmt], ctx: dict[str, Any]) -> None:
        for st in stmts:
            if isinstance(st, ast.For) and isinstance(st.target, ast.Name):
                try:
                    values = ast.literal_eval(st.iter)
                except Exception:  # noqa: BLE001
                    walk(st.body, ctx); continue
                for v in values:
                    walk(st.body, {**ctx, st.target.id: v})
            elif (isinstance(st, ast.Expr) and isinstance(st.value, ast.Call)
                  and isinstance(st.value.func, ast.Name) and st.value.func.id == "add"
                  and len(st.value.args) >= 2 and isinstance(st.value.args[1], ast.Lambda)
                  and isinstance(st.value.args[0], ast.Call) and st.value.args[0].args):
                lam = st.value.args[1]
                try:
                    fid = _eval_node(st.value.args[0].args[0], ctx)
                except Exception:  # noqa: BLE001
                    continue
                if not isinstance(fid, str):
                    continue
                subs = dict(ctx)
                params, defaults = lam.args.args, lam.args.defaults
                for p, d in zip(params[len(params) - len(defaults):], defaults):
                    try:
                        subs[p.arg] = _eval_node(d, ctx)
                    except Exception:  # noqa: BLE001
                        pass
                body = _Subst(subs).visit(copy.deepcopy(lam.body))
                ast.fix_missing_locations(body)
                out[fid] = ast.unparse(body)

    walk(fn.body, {})
    return out


# ───────────────────────── Python 表达式 → Rust(polars) 参考移植 ─────────────────────────
# 把忠实提取的因子表达式 AST 转成 polars(Rust) Expr 文本。kernel 基元（ret/roll/...）以 .over([symbol,trade_date])
# 表达日内分组。注意：Rust 为参考移植，公式/口径与 Python 一致，但未在本机用 Rust 工具链编译/数值校验，
# Python 模块为权威。接入前请按你的 polars 版本调整 API 并自测。
_RUST_OP = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}


def _rust_node(n) -> str:
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
        return f"(lit(0.0) - {_rust_node(n.operand)})"
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitAnd):   # pandas 元素级 &
        return f"{_rust_node(n.left)}.and({_rust_node(n.right)})"
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):    # pandas 元素级 |
        return f"{_rust_node(n.left)}.or({_rust_node(n.right)})"
    if isinstance(n, ast.BinOp) and type(n.op) in _RUST_OP:
        return f"({_rust_node(n.left)} {_RUST_OP[type(n.op)]} {_rust_node(n.right)})"
    if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.And):
        out = _rust_node(n.values[0])
        for v in n.values[1:]:
            out = f"{out}.and({_rust_node(v)})"
        return out
    if isinstance(n, ast.Constant):
        if isinstance(n.value, str):
            return f'lit("{n.value}")'
        if isinstance(n.value, bool):
            return f"lit({str(n.value).lower()})"
        return f"lit({float(n.value)})"
    if isinstance(n, ast.Subscript):   # df["col"]
        key = n.slice.value if isinstance(n.slice, ast.Constant) else getattr(getattr(n.slice, "value", None), "value", None)
        return f'col("{key}")'
    if isinstance(n, ast.Call):
        return _rust_call(n)
    raise ValueError(f"rust: 不支持的节点 {ast.dump(n)}")


def _rust_int(n) -> str:
    return str(int(n.value)) if isinstance(n, ast.Constant) else _rust_node(n)


def _rust_call(n: ast.Call) -> str:
    fn = n.func
    if isinstance(fn, ast.Name):
        name, a = fn.id, n.args
        if name == "safe_div":
            return f"safe_div({_rust_node(a[0])}, {_rust_node(a[1])})"
        if name == "ret":
            return f"ret({_rust_int(a[1])})"
        if name == "log_return":
            return "log_return()"
        if name == "roll":   # roll(df, s, w, op)
            op = a[3].value if isinstance(a[3], ast.Constant) else "mean"
            return f"roll_{op}({_rust_node(a[1])}, {_rust_int(a[2])})"
        if name == "roll_corr":
            return f"roll_corr({_rust_node(a[1])}, {_rust_node(a[2])}, {_rust_int(a[3])})"
        if name in ("upper_shadow", "lower_shadow", "close_position"):
            return f"{name}()"
        if name == "_g":     # _g(df, s) → s（分组在 pct_change kernel 内处理）
            return _rust_node(a[1])
        raise ValueError(f"rust: 不支持的函数 {name}")
    if isinstance(fn, ast.Attribute):   # 方法调用
        recv, meth = fn.value, fn.attr
        if meth == "abs":
            return f"{_rust_node(recv)}.abs()"
        if meth == "pct_change":
            return f"pct_change({_rust_node(recv)})"
        if meth == "where":
            return f"when({_rust_node(n.args[0])}).then({_rust_node(recv)}).otherwise(lit(NULL))"
        if meth == "eq":
            return f"{_rust_node(recv)}.eq({_rust_node(n.args[0])})"
        if meth == "gt":
            return f"{_rust_node(recv)}.gt({_rust_node(n.args[0])})"
        if meth == "astype":
            return f"{_rust_node(recv)}.cast(DataType::Float64)"
        if meth == "rank":   # df.groupby([k1,k2], ...)['col'].rank(pct=True)
            col_node, keys = _rust_groupby_rank(recv)
            return f"xs_rank({col_node}, &[{keys}])"
    raise ValueError(f"rust: 不支持的方法调用 {ast.dump(n)}")


def _rust_groupby_rank(recv) -> tuple[str, str]:
    # recv = df.groupby([...], sort=False)['col']  → (col("col"), '"k1", "k2"')
    keys = []
    col = "col(\"?\")"
    node = recv
    if isinstance(node, ast.Subscript):   # [...]['col']
        col = f'col("{node.slice.value}")' if isinstance(node.slice, ast.Constant) else col
        node = node.value
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "groupby":
        gk = node.args[0]
        if isinstance(gk, (ast.List, ast.Tuple)):
            keys = [f'"{e.value}"' for e in gk.elts if isinstance(e, ast.Constant)]
    return col, ", ".join(keys)


def _rust_expr(src: str) -> str | None:
    try:
        return _rust_node(ast.parse(src, mode="eval").body)
    except Exception:  # noqa: BLE001
        return None


def _required_columns(expr: str) -> list[str]:
    """以表达式【实际引用】的列为准（df["col"] 正则），收敛到真用到的列；helper 间接用到的 close_adj
    （log_return/ret 内部读 close_adj）按 helper 出现补入；并入分组/截面键。不透出 spec 声明却未使用的列。"""
    cols = set(re.findall(r"df\[['\"]([A-Za-z0-9_]+)['\"]\]", expr))
    if re.search(r"\b(log_return|ret|_g)\s*\(", expr):
        cols.add("close_adj")
    cols.update(["symbol", "trade_date", "minute"])
    return sorted(cols)


# ───────────────────────── 组合合成（与引擎 _compose 同口径）─────────────────────────
_COMPOSE_SRC = '''
def compose_combo(df, components, signs, coeffs=None, op="linear"):
    """把多个分量因子按 方向(signs)+系数(coeffs)+算子(op) 合成为一个截面信号，与引擎 _compose 同口径。
    components: {factor_id: 原始因子 Series}（本函数内部先各自截面稳健标准化得到 _z 再合成）。
    - linear : Σ(sign·|coeff|·z) / Σ|coeff|（有符号加权均值）。
    - rankmix: Σ(sign·z 的截面分位 · |coeff|) / Σ|coeff|（单调稳健）。
    - interact: Π(sign·z) 后再截面标准化（非线性交互）。
    """
    coeffs = coeffs or {}
    z = {fid: standardize_cross_section(df.assign(__f=s), "__f") for fid, s in components.items()}
    w = {fid: abs(float(coeffs.get(fid, 1.0))) or 1.0 for fid in components}
    keys = [df["trade_date"], df["minute"]]
    if op == "interact":
        prod = None
        for fid in components:
            v = z[fid] * signs.get(fid, 1)
            prod = v if prod is None else prod * v
        return standardize_cross_section(df.assign(__v=prod), "__v")
    if op == "rankmix":
        parts = [(z[fid] * signs.get(fid, 1)).groupby(keys, sort=False).rank(pct=True) * w[fid] for fid in components]
        return pd.concat(parts, axis=1).sum(axis=1) / (sum(w.values()) or 1.0)
    parts = [z[fid] * signs.get(fid, 1) * w[fid] for fid in components]
    return pd.concat(parts, axis=1).sum(axis=1) / (sum(w.values()) or 1.0)


def select_top(df, signal, q=0.10, direction=1):
    """每个截面(trade_date, minute)按 signal 选 top ceil(n*q) 只（direction=-1 取低分位），返回布尔选中掩码。
    与引擎计数 top-k 同口径（非分位阈值）。注意：本模块不含涨跌停/停牌可交易性数据，未做 buy_ok 过滤，
    实盘须自行用可交易掩码再过滤，否则与引擎净收益口径不一致。"""
    s = signal if direction >= 0 else -signal
    keys = [df["trade_date"], df["minute"]]
    n = s.groupby(keys, sort=False).transform("count")
    k = np.ceil(n * q).clip(lower=1)
    rank = s.groupby(keys, sort=False).rank(method="first", ascending=False)
    return rank <= k
'''.strip("\n")


# ───────────────────────── 单因子 / 组合 卡片与代码 ─────────────────────────
def _sig_metrics(c: dict) -> dict:
    o = c.get("objectives") or {}
    sig = c.get("significance") or {}
    return {
        "net_sharpe": o.get("net_sharpe"), "net_oos_ic": o.get("net_oos_ic"),
        "nw_t": (sig.get("rank_ic_nw") or {}).get("t_nw"),
        "fm_t": (sig.get("fama_macbeth") or {}).get("t_nw"),
        "sealed_ic": c.get("sealed_ic"), "significant": c.get("significant"),
    }


def _single_func_code(fid: str, expr: str, spec) -> str:
    cat = _CAT_CN.get(spec.category, spec.category)
    dirn = "+1(取高分位)" if spec.default_direction >= 0 else "-1(取低分位)"
    return (f'def f_{fid}(df):\n'
            f'    """{cat} · {spec.mechanism}\n'
            f'    公式 {spec.formula} · 方向 {dirn} · 回看 {spec.lookback} bars · 需要列 {list(spec.required_fields)}\n'
            f'    """\n'
            f'    return {expr}\n')


def _combo_func_code(name: str, factors: list[str], signs: dict, coeffs: dict, op: str, src: str, net_sharpe) -> str:
    comp_lines = ",\n".join(f'        "{f}": f_{f}(df)' for f in factors)
    sign_map = {f: int(signs[f]) for f in factors}        # signs 已按 spec.default_direction 补全
    coeff_map = {f: float(coeffs.get(f, 1.0)) for f in factors}
    ns = f"{net_sharpe:.2f}" if isinstance(net_sharpe, (int, float)) else "—"
    return (f'def {name}(df):\n'
            f'    """{src} 组合 · {" + ".join(factors)} · op={op} · 净Sharpe {ns}\n'
            f'    各分量先截面稳健标准化(_z)，再按方向/系数以 {op} 合成；select_top 取每日截面分位选股。\n'
            f'    """\n'
            f'    components = {{\n{comp_lines},\n    }}\n'
            f'    return compose_combo(df, components, signs={sign_map}, coeffs={coeff_map}, op="{op}")\n')


def _rust_single_func(fid: str, expr: str, spec) -> str | None:
    rexpr = _rust_expr(expr)
    if rexpr is None:
        return None
    cat = _CAT_CN.get(spec.category, spec.category)
    dirn = "+1(取高分位)" if spec.default_direction >= 0 else "-1(取低分位)"
    return (f"/// {cat} · {spec.mechanism}\n"
            f"/// 公式 {spec.formula} · 方向 {dirn} · 回看 {spec.lookback} bars\n"
            f"pub fn f_{fid}(df: &DataFrame) -> PolarsResult<Series> {{\n"
            f"    eval(df, {rexpr})\n}}")


def _rust_combo_func(name: str, factors: list[str], exprs: dict, signs: dict, coeffs: dict, op: str, src: str, net_sharpe) -> str | None:
    parts = []
    for f in factors:
        re_ = _rust_expr(exprs.get(f, ""))
        if re_ is None:
            return None
        parts.append(f"        ({re_}, {float(signs.get(f, 1)):.1f}, {float(coeffs.get(f, 1.0)):.1f}),")
    ns = f"{net_sharpe:.2f}" if isinstance(net_sharpe, (int, float)) else "—"
    body = "\n".join(parts)
    return (f"/// {src} 组合 · {' + '.join(factors)} · op={op} · 净Sharpe {ns}\n"
            f"pub fn {name}(df: &DataFrame) -> PolarsResult<Series> {{\n"
            f"    // (因子 Expr, sign, coeff)：各分量先 zscore 截面标准化，再按 op 合成（与 Python compose_combo 同口径）\n"
            f"    let comps: Vec<(Expr, f64, f64)> = vec![\n{body}\n    ];\n"
            f'    eval(df, compose_combo(comps, "{op}"))\n}}')


def _combo_sources(combo: dict) -> list[tuple[str, list[dict]]]:
    """both 模式分别给出 (GRPO, 前沿) 与 (MCTS, 前沿)，单模式给出 (胜者, 前沿)。"""
    if not isinstance(combo, dict):
        return []
    cmp = combo.get("comparison") or {}
    if cmp.get("grpo") and cmp.get("grpo_mcts"):
        out = []
        for s, k in (("GRPO", "grpo"), ("MCTS", "grpo_mcts")):
            front = (cmp.get(k) or {}).get("pareto_front") or []
            if front:
                out.append((s, front))
        if out:
            return out
    sm = (combo.get("config") or {}).get("search_mode")
    cmpwin = cmp.get("winner")
    src = "MCTS" if (cmpwin == "grpo_mcts" or sm == "grpo_mcts") else "GRPO"
    return [(src, combo.get("pareto_front") or [])]


def build_factor_export(registry: FactorRegistry, ranking: list, gated: list, combo: dict,
                        cfg, top_n_single: int = 8, top_n_combo: int = 5) -> dict:
    exprs = factor_expressions()
    q = (cfg.backtest.top_quantiles or [0.10])[0]
    buy_time = (combo.get("config") or {}).get("buy_time") if isinstance(combo, dict) else None
    sell_time = (combo.get("config") or {}).get("sell_time") if isinstance(combo, dict) else None

    # 单因子：优先过门控者，否则取 ranking 前列；去重保序
    rank_ic = {r.get("factor_id"): r for r in (ranking or []) if isinstance(r, dict)}
    gated_ids = [g.get("factor_id") if isinstance(g, dict) else g for g in (gated or [])]
    single_ids = list(dict.fromkeys([g for g in gated_ids if g in registry]
                                    + [r["factor_id"] for r in (ranking or []) if isinstance(r, dict) and r.get("factor_id") in registry]))[:top_n_single]

    used_factor_ids: set[str] = set()
    single_cards: list[dict] = []
    for fid in single_ids:
        if fid not in exprs:
            continue
        spec = registry.spec(fid)
        used_factor_ids.add(fid)
        rk = rank_ic.get(fid) or {}
        single_cards.append({
            "name": fid, "kind": "single", "source": "single",
            "category": _CAT_CN.get(spec.category, spec.category), "mechanism": spec.mechanism,
            "formula": spec.formula, "direction": spec.default_direction, "lookback": spec.lookback,
            "horizon_class": spec.horizon_class, "required_fields": _required_columns(exprs[fid]),
            "gated": fid in gated_ids,
            "metrics": {"rank_ic": rk.get("rank_ic"), "icir": rk.get("icir")},
            "func_name": f"f_{fid}", "python_code": _single_func_code(fid, exprs[fid], spec),
            "rust_code": _rust_single_func(fid, exprs[fid], spec),
            "usage": f'signal = f_{fid}(df)  # 原始因子值\nz = standardize_cross_section(df.assign(__f=signal), "__f")\npicks = select_top(df, z, q={q}, direction={spec.default_direction})',
        })

    # 组合：GRPO / MCTS 各自前沿 top_n_combo
    grpo_cards: list[dict] = []
    mcts_cards: list[dict] = []
    combo_func_codes: list[str] = []
    for src, front in _combo_sources(combo):
        bucket = mcts_cards if src == "MCTS" else grpo_cards
        for i, c in enumerate(front[:top_n_combo]):
            facs = [f for f in (c.get("factors") or []) if f in registry and f in exprs]
            if len(facs) < 2:
                continue
            used_factor_ids.update(facs)
            name = f"combo_{src.lower()}_{i + 1}"
            m = _sig_metrics(c)
            # signs 缺省必须用 spec.default_direction（与引擎合成补默认方向一致）：候选 signs 仅含被翻转因子，
            # 未翻转的负方向因子(rev_*/volatility_* 等 default_direction=-1)缺省补 1 会方向相反、与 _compose 不符。
            dir_of = {f: registry.spec(f).default_direction for f in facs}
            resolved_signs = {f: int((c.get("signs") or {}).get(f, dir_of[f])) for f in facs}
            resolved_coeffs = {f: float((c.get("coeffs") or {}).get(f, 1.0)) for f in facs}
            code = _combo_func_code(name, facs, resolved_signs, resolved_coeffs, c.get("op", "linear"), src, m.get("net_sharpe"))
            combo_func_codes.append(code)
            bucket.append({
                "name": " + ".join(facs), "kind": "combo", "source": src, "op": c.get("op", "linear"),
                "factors": facs, "signs": resolved_signs,
                "coeffs": resolved_coeffs,
                "mechanism": f"{src} 搜索得到的多因子组合（{c.get('op', 'linear')} 合成）。各分量先截面标准化，再按方向/系数合成为单一截面信号。",
                "metrics": m, "func_name": name, "python_code": code,
                "rust_code": _rust_combo_func(name, facs, exprs, resolved_signs, resolved_coeffs, c.get("op", "linear"), src, m.get("net_sharpe")),
                "usage": f'sig = {name}(df)\npicks = select_top(df, sig, q={q}, direction=1)',
            })

    # 自包含模块：kernel + 标准化 + 合成 + 全部用到的单因子函数 + 组合函数 + 注册表 + agent 适配
    used_sorted = [f for f in registry.ids() if f in used_factor_ids]
    factor_defs = "\n\n".join(_single_func_code(f, exprs[f], registry.spec(f)) for f in used_sorted if f in exprs)
    combo_defs = "\n\n".join(combo_func_codes)
    # FACTORS 键统一用 func_name（单因子 f_<id>、组合 combo_<x>），与 manifest name/call 一致，
    # 使 signal_today(df, name) 对单因子与组合都能查表（修复 manifest 名查 FACTORS 必 KeyError）。
    registry_items = ",\n".join(
        [f'    "f_{f}": (f_{f}, {{"kind": "single", "direction": {registry.spec(f).default_direction}}})' for f in used_sorted if f in exprs]
        + [f'    "{card["func_name"]}": ({card["func_name"]}, {{"kind": "combo", "source": "{card["source"]}", "direction": 1}})'
           for card in (grpo_cards + mcts_cards)]
    )
    module_code = _assemble_module(factor_defs, combo_defs, registry_items, q, buy_time)

    # Rust(polars) 参考移植：单因子 + 组合函数（kernel + eval + compose_combo）。Python 为权威。
    rust_single = "\n\n".join(filter(None, (_rust_single_func(f, exprs[f], registry.spec(f)) for f in used_sorted if f in exprs)))
    rust_combos = "\n\n".join(c["rust_code"] for c in (grpo_cards + mcts_cards) if c.get("rust_code"))
    rust_module = _assemble_rust_module(rust_single, rust_combos)

    # 对外对接 manifest
    manifest_factors = (
        [{"name": c["func_name"], "label": c["name"], "kind": "single", "source": "single",
          "direction": c["direction"], "top_quantile": q, "call": f'{c["func_name"]}(df)',
          "required_columns": c["required_fields"], "mechanism": c["mechanism"],
          "signal": "截面因子暴露：方向归一后越大越偏多（direction=-1 表示取低分位）。"} for c in single_cards]
        + [{"name": c["func_name"], "label": c["name"], "kind": "combo", "source": c["source"],
            "direction": 1, "top_quantile": q, "call": f'{c["func_name"]}(df)',
            "required_columns": sorted({col for f in c["factors"] for col in _required_columns(exprs[f])}),
            "mechanism": c["mechanism"], "signal": "合成截面信号：越大越偏多；select_top 取每日截面 top 分位等权。"}
           for c in (grpo_cards + mcts_cards)]
    )

    return {
        "single_factors": single_cards, "grpo_combos": grpo_cards, "mcts_combos": mcts_cards,
        "module_filename": "mfa_factors_export.py", "module_code": module_code,
        "rust_filename": "mfa_factors_export.rs", "rust_module": rust_module,
        "manifest": {
            "panel_schema": {"row": "一行 = 一个 (symbol, trade_date, minute) 分钟 bar",
                             "required_columns_global": sorted({col for c in (single_cards) for col in c["required_fields"]}
                                                               | {"symbol", "trade_date", "minute"}),
                             "resolution": cfg.resolution, "caliber_version": cfg.caliber_version},
            "buy_time": buy_time, "sell_time": sell_time, "top_quantile": q,
            "factors": manifest_factors,
            "agent_adapter_example": _AGENT_ADAPTER.format(q=q, buy_time=buy_time or "10:00"),
        },
        "counts": {"single": len(single_cards), "grpo": len(grpo_cards), "mcts": len(mcts_cards)},
        "caveat": ("代码表达式经 AST 忠实提取自 alphaforge.core.factors.library，与引擎计算一致；指标取自本次运行既有产物，"
                   "未跨候选多重校正的组合显著性仅作对照。下游使用须遵守同样的无前视/复权口径，并自行承担实盘风险。"),
    }


# manifest 展示用：外部系统如何 import 本模块得到"今日选股"（仅作文档，不在模块内执行）
_AGENT_ADAPTER = '''# === Agentic 接入示例：用某因子得到"今日选股"，供交易 Agent 直接调用 ===
# 假设 df 为最新分钟面板（含 symbol/trade_date/minute 及所需列）。
from mfa_factors_export import signal_today

names = signal_today(df, "combo_mcts_1", q={q}, at_minute="{buy_time}")  # 返回今日等权买入标的列表
# 交易 Agent 据此下单（等权）；切换 factor_name 即可换用任一交付因子/组合。
'''

# 模块内联用：signal_today 函数本体（依赖均在本模块内，故不 import 自身）
_SIGNAL_TODAY = '''
def signal_today(df, factor_name, q={q}, at_minute="{buy_time}"):
    """用某交付因子/组合得到"今日选股"（截面 top-k、限定到最新交易日的买点 bar），供交易 Agent 直接调用。
    返回去重后的等权买入标的列表；factor_name 取自 FACTORS 键。
    at_minute 需与面板 minute 列同类型（生产为 'HH:MM' 字符串）。"""
    fn, meta = FACTORS[factor_name]
    raw = fn(df)
    sig = raw if meta["kind"] == "combo" else standardize_cross_section(df.assign(__f=raw), "__f")
    picks = select_top(df, sig, q=q, direction=meta["direction"])
    today = df["trade_date"].max()
    bar = df[picks & (df["minute"] == at_minute) & (df["trade_date"] == today)]
    return sorted(set(bar["symbol"].tolist()))
'''


def _assemble_module(factor_defs: str, combo_defs: str, registry_items: str, q: float, buy_time) -> str:
    header = ('"""自包含因子执行模块（由分钟因子研究引擎导出）。\n\n'
              '基元/标准化忠实内联自引擎；因子函数表达式 AST 提取自因子库，计算与引擎一致。\n'
              '输入 df：一行 = 一个 (symbol, trade_date, minute) 分钟 bar，需含各因子 required 列。\n'
              '无第三方依赖（仅 numpy/pandas），可直接拷贝运行并接入外部系统。\n"""\n')
    kernel = "\n\n".join([_func_source(_utils.safe_div)]
                         + [_func_source(getattr(_lib, n)) for n in _KERNEL_FUNCS])
    norm = "_MAD_SCALE = 1.4826\n\n" + "\n\n".join(_func_source(getattr(_norm, n)) for n in _NORM_FUNCS)
    return "\n\n".join([
        header, "from __future__ import annotations", "import numpy as np\nimport pandas as pd",
        "# ── kernel 基元（忠实内联自 alphaforge.core.factors.library / alphaforge.core.utils）──", kernel,
        "# ── 截面稳健标准化（忠实内联自 alphaforge.core.factors.normalize）──", norm,
        "# ── 组合合成与选股（与引擎 _compose 同口径）──", _COMPOSE_SRC,
        "# ── 本次运行交付的单因子 ──", factor_defs or "# （无）",
        "# ── 本次运行交付的组合 ──", combo_defs or "# （无）",
        "# ── 注册表：名称 -> (函数, 元信息) ──", f"FACTORS = {{\n{registry_items}\n}}",
        "# ── 今日选股入口（供交易 Agent 直接调用）──", _SIGNAL_TODAY.format(q=q, buy_time=buy_time or "10:00"),
    ]) + "\n"


# ───────────────────────── Rust(polars) 参考移植模块 ─────────────────────────
_RUST_HEADER = '''// 因子执行模块 · Rust(polars) 参考移植（由分钟因子研究引擎导出）。
//
// ⚠ 参考实现：公式/口径与 Python 一致（表达式 AST 提取自同一因子库），但【未在本机用 Rust 工具链
//   编译或数值校验】。Python 模块（mfa_factors_export.py）为权威、已逐元素与引擎对齐。
//   接入前请按你使用的 polars 版本核对 API、补齐 Cargo 依赖（polars = { features=["lazy"] }）并自测。
//
// 输入 df：一行 = 一个 (symbol, trade_date, minute) 分钟 bar，按 (symbol, trade_date, minute) 升序。
// kernel 以 .over([symbol, trade_date]) 表达日内分组（与 Python 一致，不跨夜）。

use polars::prelude::*;

fn grp() -> Vec<Expr> { vec![col("symbol"), col("trade_date")] }
fn sec() -> Vec<Expr> { vec![col("trade_date"), col("minute")] }

fn eval(df: &DataFrame, e: Expr) -> PolarsResult<Series> {
    Ok(df.clone().lazy().select([e.alias("factor")]).collect()?.column("factor")?.clone())
}

// 分母近零置 NULL，避免 inf 污染（对应 Python safe_div）
fn safe_div(a: Expr, b: Expr) -> Expr {
    when(b.clone().abs().lt(lit(1e-12))).then(lit(NULL)).otherwise(a / b)
}
fn log_return() -> Expr { (col("close_adj").pct_change(lit(1)).over(grp()) + lit(1.0)).log(std::f64::consts::E) }
fn ret(w: i64) -> Expr { (col("close_adj") / col("close_adj").shift(lit(w)).over(grp()) - lit(1.0)) }
fn pct_change(s: Expr) -> Expr { s.pct_change(lit(1)).over(grp()) }

fn roll_opts(w: usize) -> RollingOptionsFixedWindow {
    RollingOptionsFixedWindow { window_size: w, min_periods: (w / 3).clamp(2, 6).min(w.max(1)), ..Default::default() }
}
fn roll_mean(s: Expr, w: i64) -> Expr { s.rolling_mean(roll_opts(w as usize)).over(grp()) }
fn roll_std(s: Expr, w: i64) -> Expr { s.rolling_std(roll_opts(w as usize)).over(grp()) }
fn roll_sum(s: Expr, w: i64) -> Expr { s.rolling_sum(roll_opts(w as usize)).over(grp()) }
fn roll_skew(s: Expr, w: i64) -> Expr { s.rolling_skew(w as usize, true).over(grp()) }
fn roll_corr(a: Expr, b: Expr, w: i64) -> Expr {
    // corr = (E[ab]-E[a]E[b]) / (std_a·std_b)（与 Python roll_corr 同口径）
    let ma = roll_mean(a.clone(), w); let mb = roll_mean(b.clone(), w);
    let cov = roll_mean(a.clone() * b.clone(), w) - ma.clone() * mb.clone();
    let va = roll_mean(a.clone() * a, w) - ma.clone() * ma;
    let vb = roll_mean(b.clone() * b, w) - mb.clone() * mb;
    safe_div(cov, (va.clip_min(lit(0.0)) * vb.clip_min(lit(0.0))).sqrt())
}
fn close_position() -> Expr { ((col("close") - col("low")) / (col("high") - col("low"))).clip(lit(0.0), lit(1.0)) }
fn upper_shadow() -> Expr {
    ((col("high") - max_horizontal([col("open"), col("close")]).unwrap()) / (col("high") - col("low"))).clip(lit(0.0), lit(1.0))
}
fn lower_shadow() -> Expr {
    ((min_horizontal([col("open"), col("close")]).unwrap() - col("low")) / (col("high") - col("low"))).clip(lit(0.0), lit(1.0))
}
// 截面分位（pct rank over (trade_date, minute)）：rank / count
fn xs_rank(s: Expr, keys: &[&str]) -> Expr {
    let over: Vec<Expr> = keys.iter().map(|k| col(*k)).collect();
    s.clone().rank(RankOptions { method: RankMethod::Average, descending: false }, None).over(over.clone())
        / s.count().over(over)
}
// 截面稳健标准化（winsorize + robust z，over (trade_date, minute)）：与 Python standardize_cross_section 同口径
fn zscore(e: Expr) -> Expr {
    let med = e.clone().median().over(sec());
    let mad = (e.clone() - med.clone()).abs().median().over(sec()) * lit(1.4826);
    let w = e.clip((med.clone() - lit(5.0) * mad.clone()), (med.clone() + lit(5.0) * mad.clone()));
    let medw = w.clone().median().over(sec());
    let madw = (w.clone() - medw.clone()).abs().median().over(sec()) * lit(1.4826);
    safe_div(w - medw, madw)
}
// 组合合成（与 Python compose_combo 同口径）：comps = [(因子 Expr, sign, coeff)]
fn compose_combo(comps: Vec<(Expr, f64, f64)>, op: &str) -> Expr {
    let wsum: f64 = comps.iter().map(|c| c.2.abs().max(1e-9)).sum::<f64>().max(1.0);
    match op {
        "interact" => {
            let mut prod: Option<Expr> = None;
            for (e, s, _) in comps { let v = zscore(e) * lit(s); prod = Some(prod.map_or(v.clone(), |p| p * v)); }
            zscore(prod.unwrap())
        }
        "rankmix" => {
            let mut acc: Option<Expr> = None;
            for (e, s, c) in comps {
                let part = xs_rank(zscore(e) * lit(s), &["trade_date", "minute"]) * lit(c.abs());
                acc = Some(acc.map_or(part.clone(), |a| a + part));
            }
            acc.unwrap() / lit(wsum)
        }
        _ => {  // linear
            let mut acc: Option<Expr> = None;
            for (e, s, c) in comps {
                let part = zscore(e) * lit(s * c);
                acc = Some(acc.map_or(part.clone(), |a| a + part));
            }
            acc.unwrap() / lit(wsum)
        }
    }
}'''


def _assemble_rust_module(rust_single: str, rust_combos: str) -> str:
    return "\n\n".join([
        _RUST_HEADER,
        "// ── 本次运行交付的单因子 ──", rust_single or "// （无）",
        "// ── 本次运行交付的组合 ──", rust_combos or "// （无）",
    ]) + "\n"
