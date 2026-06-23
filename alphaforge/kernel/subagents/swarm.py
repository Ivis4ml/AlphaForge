"""Agent Swarm：派出多个子代理（工人）并行探索，再由协调者合并（codex/claude-code 式 swarm）。

两种模式：
- factors：K 个工人各认领一个"视角/因子家族"，并行提出候选因子并在 train/val 上自检（不碰 sealed）；
  协调者汇总去重、贪心前向组合成多因子策略，封闭段【仅开一次】评估（保持密封协议）。
  对应"派子代理分别找因子组合策略"。
- stocks：K 个工人各分析一只股票（日内），协调者统计哪个因子跨股稳健。对应"多股票分析"。

并行用线程池；claude -p 子进程在各线程内调用。事件按 worker 分泳道（emit 带 worker=）。
线程安全：工人只读共享面板，候选的标准化/IC 用只读辅助函数计算，绝不并发改写共享 DataFrame。
"""

from __future__ import annotations

import datetime as _dt
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from alphaforge.config import AppConfig
from alphaforge.core.factors import dsl
from alphaforge.core.factors.normalize import robust_z, winsorize_mad
from alphaforge.core.governance.sealed import (
    _forward_ret_frame,
    slice_panel,
    split_windows,
    window_ic,
)
from alphaforge.core.utils import get_logger
from alphaforge.kernel import io as events
from alphaforge.kernel import llm
from alphaforge.kernel.subagents import proposer

log = get_logger("alphaforge.kernel.subagents.swarm")

# 因子模式的工人视角（家族 + 提示），与因子库 8 大类呼应
LENSES = [
    {"id": 1, "name": "短期反转", "focus": "围绕 1-20 期收益反转与隔夜跳空回补构造横截面反转因子。",
     "families": ("short_reversal",), "base": ("ret_5", "ret_20")},
    {"id": 2, "name": "量价异动", "focus": "围绕成交额异动/量比与价格背离构造量驱动因子。",
     "families": ("amount", "liquidity"), "base": ("amt_surge_20", "amt_surge_60")},
    {"id": 3, "name": "波动与路径", "focus": "围绕已实现波动、路径效率、振幅构造风险/趋势质量因子。",
     "families": ("volatility_path",), "base": ("vol_20", "path_eff_20")},
    {"id": 4, "name": "VWAP 与形态", "focus": "围绕日内 VWAP 偏离、收盘位置、上下影构造日内形态因子。",
     "families": ("intraday_shape",), "base": ("close_pos", "vwap_adj")},
    {"id": 5, "name": "跨类交互", "focus": "把动量/反转与量能、波动做乘除交互，寻找条件化的复合因子。",
     "families": ("interaction",), "base": ("ret_20", "amt_surge_20")},
    {"id": 6, "name": "动量延续", "focus": "围绕风险调整动量与路径效率过滤，寻找延续型信号。",
     "families": ("short_momentum",), "base": ("ret_10", "ret_20")},
]


# ---- 线程安全的只读评估辅助（B-1 单一口径来源）----
# 与 normalize.standardize_cross_section / sealed.window_ic 同口径，但作用于内存序列、只读 panel
# 分组键，绝不在共享 DataFrame 上加列，供 Swarm 工人线程安全调用。
def _std_cs(raw: pd.Series, panel: pd.DataFrame) -> pd.Series:
    """对候选 Series 做横截面去极值+稳健标准化（只读 panel 分组键，不加列）。"""
    return raw.groupby([panel["trade_date"], panel["minute"]], sort=False).transform(
        lambda s: robust_z(winsorize_mad(s)))


def _window_ic_series(panel: pd.DataFrame, z: pd.Series, window, buy: str, sell: str) -> float | None:
    """某时间窗内、内存标准化序列的横截面 RankIC（只读，不加列）。与 window_ic 同口径。"""
    from alphaforge.core.backtest.metrics import ic_series, ic_summary

    lo, hi = window
    mask = (panel["trade_date"] >= lo) & (panel["trade_date"] <= hi)
    sub = panel[mask]
    if sub.empty:
        return None
    fwd = _forward_ret_frame(sub, buy, sell)
    tmp = sub[["trade_date", "symbol", "minute"]].copy()
    tmp["_f"] = z[mask].to_numpy()
    fbuy = tmp[tmp["minute"].eq(buy)][["trade_date", "symbol", "_f"]].drop_duplicates(["trade_date", "symbol"])
    df = fbuy.merge(fwd, on=["trade_date", "symbol"], how="inner")
    df = df[df["buy_ok"].fillna(False)].rename(columns={"_f": "f", "fwd_ret": "r"})   # 与 evaluate_factor_ic 同口径
    if df.empty:
        return None
    return ic_summary(ic_series(df, "f", "r"))["rank_ic"]


def _worker_ctx(run_id, sink, fn, *args):
    """在工人线程内统一绑定 sink + current_run，结束清理 thread-local。

    集中管理避免线程池复用时上一个任务的 sink/run_id 残留（CPython 复用 OS 线程标识）。
    """
    events.set_sink(sink)
    events.set_current_run(run_id)
    try:
        return fn(*args)
    finally:
        events.set_current_run(None)
        events.set_sink(None)


def _worker_factors(lens: dict, seeds: list[dict], registry, panel: pd.DataFrame, windows, cfg: AppConfig,
                    sink, use_llm: bool, mdl: str, per_worker: int = 4) -> dict:
    """一个因子工人：按视角提候选 → train/val 自检（不碰 sealed）→ 返回接受的卡片。

    sink/current_run 已由 _worker_ctx 在入口绑定、finally 清理（线程池复用安全）。
    """
    events.check_cancel()   # 工人入口检查（取消时各工人尽早退出）
    wid = lens["id"]
    rb, rs = cfg.representative_combo
    events.emit("think", f"工人 {wid} · {lens['name']}", phase="工人并行", worker=wid, thinking=lens["focus"])

    # 候选来源：LLM 编辑器（带视角指令）优先；否则离线变体（该视角的种子）
    cands: list[dict] = []
    lens_seeds = [s for s in seeds if registry.spec(s["factor_id"]).category in lens["families"]][:3]
    if not lens_seeds:
        lens_seeds = seeds[(wid - 1) % max(1, len(seeds)):][:3] or seeds[:3]
    if use_llm and llm.available(cfg.agent.provider):
        cands = _llm_propose(lens, lens_seeds, cfg, mdl)
    if not cands:
        for s in lens_seeds:
            cands += proposer._offline_variants(registry.spec(s["factor_id"]), per_worker)
    events.emit("tool", f"工人 {wid} 提出 {len(cands)} 个候选", phase="工人并行", worker=wid,
                method=("claude -p 编辑器" if (use_llm and cands and cands[0].get("origin") == "llm_variant" and llm.available(cfg.agent.provider)) else "离线变体"))

    accepted: list[dict] = []
    acc_z: dict[str, pd.Series] = {}
    for c in cands:
        events.check_cancel()   # 候选循环内检查，使取消在工人内尽早抛出（缩短 shutdown(wait) 阻塞窗口）
        try:
            raw = pd.to_numeric(dsl.evaluate(c["dsl_spec"], panel), errors="coerce")
        except Exception:  # noqa: BLE001
            continue
        finite = raw.replace([np.inf, -np.inf], np.nan).dropna()
        if len(finite) < max(50, 0.05 * len(panel)) or finite.nunique() < 5:
            continue
        z = _std_cs(raw, panel)
        tic = _window_ic_series(panel, z, windows.train, rb, rs)
        vic = _window_ic_series(panel, z, windows.val, rb, rs)
        if tic is None or vic is None:
            continue
        exp = c.get("expected_sign")
        if not exp:
            base = c.get("base")
            exp = registry.spec(base).default_direction if (base and base in registry) else 1
        # 工人是【封闭前提议】阶段：保留 val 显著 + 符合经济先验方向；train/val 一致作信息项不作硬门控。
        # 最终密封由协调者仅开一次（LLM/工人永不接触 sealed），过拟合防线在协调者侧。
        sig_ok = abs(vic) >= 0.012 and np.sign(vic) == np.sign(exp)
        # 去重：与本工人已接受的高相关则跳过
        dup = False
        for zz in acc_z.values():
            cc = pd.concat([z, zz], axis=1).corr().iloc[0, 1]
            if pd.notna(cc) and abs(cc) > 0.9:
                dup = True
                break
        if sig_ok and not dup:
            acc_z[c["candidate_id"]] = z
            accepted.append({"candidate_id": c["candidate_id"], "formula": c.get("formula", ""),
                             "hypothesis": c.get("hypothesis", ""), "mechanism": c.get("mechanism", ""),
                             "expected_sign": int(np.sign(exp) or 1), "dsl_spec": c["dsl_spec"],
                             "train_ic": round(float(tic), 5), "val_ic": round(float(vic), 5), "lens": lens["name"]})
    events.emit("result", f"工人 {wid} 完成：接受 {len(accepted)}/{len(cands)}", phase="工人并行", worker=wid,
                level="good" if accepted else "info",
                metrics={"提议": len(cands), "接受": len(accepted),
                         "最佳val_ic": max((a["val_ic"] for a in accepted), key=abs, default=None)})
    return {"lens": lens["name"], "lens_id": wid, "focus": lens["focus"],
            "n_proposed": len(cands), "accepted": accepted}


def _llm_propose(lens: dict, seeds: list[dict], cfg: AppConfig, mdl: str) -> list[dict]:
    seed_txt = "、".join(s["factor_id"] for s in seeds) or "（无）"
    prompt = (
        f"研究视角：{lens['name']}——{lens['focus']}\n可参考基因子：{seed_txt}\n"
        f"可用算子与基信号：{dsl.ACTION_SPACE}\n"
        "请在该视角下提出 4 个【新】分钟线因子候选，每个含可证伪假设与预期 RankIC 方向。"
        "只输出 JSON 数组，每项 {\"candidate_id\",\"dsl_spec\",\"expected_sign\":1或-1,\"hypothesis\",\"mechanism\"}。")
    sys = "你是 A 股分钟线因子研究员。核心 alpha 仅来自分钟 OHLCV/量/额。严禁未来函数。只输出 JSON 数组。"
    text = llm.complete(prompt, sys, cfg.agent.provider, mdl, timeout=120)
    out = []
    for s in llm.parse_specs(text or ""):
        if not isinstance(s, dict) or "dsl_spec" not in s:
            continue
        try:
            formula = dsl.describe(s["dsl_spec"])
        except Exception:  # noqa: BLE001
            continue
        out.append({"candidate_id": s.get("candidate_id", f"l{lens['id']}_{len(out)}"), "dsl_spec": s["dsl_spec"],
                    "formula": formula, "expected_sign": int(s["expected_sign"]) if s.get("expected_sign") in (1, -1, "1", "-1") else 1,
                    "hypothesis": s.get("hypothesis", ""), "mechanism": s.get("mechanism", ""), "origin": "llm_variant", "base": ""})
    return out


def _merge_factors(pool: list[dict], panel: pd.DataFrame, windows, cfg: AppConfig) -> dict:
    """协调者：跨工人去重 → 贪心前向组合（val）→ 封闭段仅评估一次。"""
    from alphaforge.kernel.runtime import combine

    rb, rs = cfg.representative_combo
    # 跨工人构造标准化列（协调者单线程，可安全加临时列）
    col_card: dict[str, dict] = {}
    for c in pool:
        col = f"swarm__{c['candidate_id']}"
        if col in panel.columns:
            continue
        try:
            panel[col] = _std_cs(pd.to_numeric(dsl.evaluate(c["dsl_spec"], panel), errors="coerce"), panel)
            col_card[col] = c
        except Exception:  # noqa: BLE001
            continue
    cols = list(col_card)
    if not cols:
        return {"n_pool": len(pool), "ensemble": None, "note": "无可用候选。"}
    # 去重：保留 val_ic 较高者
    keep: list[str] = []
    corr = panel[cols].corr().abs() if len(cols) > 1 else None
    for col in sorted(cols, key=lambda c: abs(col_card[c]["val_ic"]), reverse=True):
        if corr is not None and any(corr.loc[col, k] > 0.9 for k in keep):
            continue
        keep.append(col)
    directions = {col: col_card[col]["expected_sign"] for col in keep}

    # 贪心前向（val）
    selected: list[str] = []
    best_abs = 0.0
    traj = []
    remaining = list(keep)
    while remaining and len(selected) < cfg.agent.discovery_trials and len(selected) < 8:
        scored = []
        for c in remaining:
            panel["__sw_tmp"] = combine.combine_equal_z(panel, selected + [c], directions)
            ic = window_ic(panel, "__sw_tmp", windows.val, rb, rs)
            scored.append((c, ic if ic is not None else 0.0))
        c_best, ic_best = max(scored, key=lambda x: abs(x[1]))
        if abs(ic_best) <= best_abs + 1e-4:
            break
        selected.append(c_best)
        remaining.remove(c_best)
        best_abs = abs(ic_best)
        traj.append({"added": col_card[c_best]["candidate_id"], "n_factors": len(selected), "val_ic": round(ic_best, 5)})
    if not selected:
        return {"n_pool": len(pool), "n_dedup": len(keep), "ensemble": None, "note": "无正增量组合，最优为单因子。"}

    panel["__sw_final"] = combine.combine_equal_z(panel, selected, directions)
    val_ic = window_ic(panel, "__sw_final", windows.val, rb, rs)
    sealed_ic = window_ic(panel, "__sw_final", windows.sealed, rb, rs)   # 封闭段：仅此一次
    best_single = max((abs(col_card[c]["val_ic"]) for c in keep), default=None)
    constituents = [{"candidate_id": col_card[c]["candidate_id"], "formula": col_card[c]["formula"],
                     "lens": col_card[c]["lens"], "hypothesis": col_card[c]["hypothesis"],
                     "val_ic": col_card[c]["val_ic"], "expected_sign": col_card[c]["expected_sign"]} for c in selected]
    # 对抗 critic（B-2）：协调者对合并组合做对抗检验
    from alphaforge.kernel.subagents.critic import critique_factor
    critique = critique_factor({
        "name": "swarm_ensemble", "val_ic": val_ic, "sealed_ic": sealed_ic,
        "sealed_status": "sealed_failed" if (sealed_ic is not None and abs(sealed_ic) < 0.01) else None,
    }, use_llm=False)
    return {
        "n_pool": len(pool), "n_dedup": len(keep), "method": "swarm_greedy_forward",
        "n_factors": len(selected), "constituents": constituents, "selection_trajectory": traj,
        "val_ic": None if val_ic is None else round(val_ic, 5),
        "sealed_ic": None if sealed_ic is None else round(sealed_ic, 5),
        "best_single_val_abs_ic": None if best_single is None else round(best_single, 5),
        "beats_best_single": None if (val_ic is None or best_single is None) else bool(abs(val_ic) > best_single),
        "critique": critique,
    }


def _swarm_factors(cfg, goal, start, end, symbols, n_workers, use_llm, mdl, writer, run_id="") -> dict:
    from alphaforge.core.factors.library import build_default_registry, compute_factor_matrix
    from alphaforge.core.factors.normalize import standardize_cross_section
    from alphaforge.providers.data.panel import build_panel

    events.check_cancel()
    events.emit("tool", "构建共享面板与因子矩阵", phase="规划", method="build_panel")
    panel, meta = build_panel(cfg, start, end, symbols=symbols)
    registry = build_default_registry()
    events.check_cancel()
    fm, _ = compute_factor_matrix(panel, registry)
    for fid in registry.ids():
        events.check_cancel()   # 标准化逐因子检查（取消在因子矩阵阶段也能尽早生效）
        fm[fid + "_z"] = standardize_cross_section(fm, fid)
    windows = split_windows(fm, 0.6, 0.2)
    rb, rs = cfg.representative_combo
    seeds = []
    for fid in registry.ids():
        col = fid + "_z" if (fid + "_z") in fm.columns else fid
        if col not in fm.columns:
            continue
        tic = window_ic(fm, col, windows.train, rb, rs)
        if tic is not None:
            seeds.append({"factor_id": fid, "train_ic": round(tic, 5)})
    seeds.sort(key=lambda s: abs(s["train_ic"]), reverse=True)

    lenses = LENSES[: max(2, min(n_workers, len(LENSES)))]
    events.emit("phase", f"派出 {len(lenses)} 个子代理并行探索", phase="工人并行", level="good",
                thinking="每个工人认领一个因子视角，并行提出候选并在 train/val 自检（不碰 sealed）。",
                detail="、".join(f"工人{l['id']}:{l['name']}" for l in lenses))
    sink = events.get_sink()
    with ThreadPoolExecutor(max_workers=min(len(lenses), 6)) as ex:
        worker_results = list(ex.map(
            lambda l: _worker_ctx(run_id, sink, _worker_factors, l, seeds, registry, fm, windows, cfg, sink, use_llm, mdl), lenses))

    events.set_sink(sink)  # 回到协调者线程的 sink（工人在各自线程，主线程 thread-local 未被触碰）
    pool = [a for w in worker_results for a in w["accepted"]]
    events.emit("tool", "协调者合并：去重 + 贪心前向组合 + 封闭段评估一次", phase="合并", method="coordinator",
                thinking="把所有工人接受的候选汇总，去冗余后贪心组合多因子策略，封闭段仅开一次评估。",
                metrics={"候选池": len(pool)})
    merged = _merge_factors(pool, fm, windows, cfg)
    if merged.get("n_factors"):
        events.emit("result", "Swarm 组合完成", phase="合并", level="good",
                    metrics={"成分": merged.get("n_factors"), "val_ic": merged.get("val_ic"),
                             "封闭 IC": merged.get("sealed_ic"), "超最佳单因子": merged.get("beats_best_single")},
                    artifact={"type": "swarm_run", "ref": "swarm_run", "section": "merged"})
    else:
        events.emit("info", "未形成多因子组合", phase="合并", detail=str(merged.get("note", "")),
                    artifact={"type": "swarm_run", "ref": "swarm_run", "section": "merged"})
    return {"mode": "factors", "windows": windows.as_dict(), "workers": worker_results, "merged": merged,
            "n_workers": len(lenses), "seeds_top": seeds[:8], "data_meta": meta}


def _worker_stock(symbol: str, start, end, cfg, sink, wid: int) -> dict:
    """一个股票工人：日内审计→因子→测因子→策略→回测（净收益经手续费压力）。

    sink/current_run 由 _worker_ctx 在入口绑定、finally 清理（线程池复用安全）。
    """
    from alphaforge.core.state import intraday
    from alphaforge.providers.data.sources import read_minute_range, trading_days_between

    events.check_cancel()
    events.emit("think", f"工人 {wid} · {symbol}", phase="工人并行", worker=wid, thinking=f"分析 {symbol} 的日内动量/反转。")
    dates = trading_days_between(cfg.data, start, end)
    raw = read_minute_range(cfg.data, dates, [symbol])
    if raw is None or raw.empty:
        events.emit("warn", f"工人 {wid} · {symbol} 无数据", phase="工人并行", worker=wid, level="warn")
        return {"symbol": symbol, "available": False}
    events.check_cancel()   # 测因子/回测前检查（最慢段之前）
    df = intraday.forward_returns(intraday.prepare(raw), [1, 2, 4])
    tests = intraday.test_factors(df, list(intraday.FACTOR_DEFS.keys()), [1, 2, 4], cfg.resolution)
    best = intraday.pick_best(tests)
    bt = {}
    if best:
        rules = intraday.draft_strategy(best, df)
        bt = intraday.backtest(df, rules)
    fee3 = next((x["tradable"] for x in bt.get("fee_stress", []) if abs(x["fee"] - 0.0003) < 1e-9), None)
    events.emit("result", f"工人 {wid} · {symbol} 完成", phase="工人并行", worker=wid, level="good" if best else "info",
                metrics={"最佳因子": (best or {}).get("factor"), "IC": (best or {}).get("ic"),
                         "胜率": bt.get("win_rate"), "3bp可交易": fee3})
    return {"symbol": symbol, "available": True, "best": best, "win_rate": bt.get("win_rate"),
            "gross_mean_return": bt.get("gross_mean_return"), "fee3_tradable": fee3,
            "direction": (intraday.draft_strategy(best, df).get("direction") if best else None)}


def _swarm_stocks(cfg, goal, start, end, symbols, n_workers, writer, run_id="") -> dict:
    syms = (symbols or ["300308", "000625", "002415", "600519", "000001", "300750"])[: max(2, n_workers)]
    events.check_cancel()
    events.emit("phase", f"派出 {len(syms)} 个子代理并行分析股票", phase="工人并行", level="good",
                thinking="每个工人独立分析一只股票的日内策略，协调者再看哪个因子跨股稳健。",
                detail="、".join(syms))
    sink = events.get_sink()
    with ThreadPoolExecutor(max_workers=min(len(syms), 6)) as ex:
        results = list(ex.map(lambda iw: _worker_ctx(run_id, sink, _worker_stock, iw[1], start, end, cfg, sink, iw[0] + 1), list(enumerate(syms))))
    events.set_sink(sink)
    avail = [r for r in results if r.get("available") and r.get("best")]
    from collections import Counter
    fac_count = Counter(r["best"]["factor"] for r in avail)
    consensus = fac_count.most_common(1)[0] if fac_count else None
    events.emit("tool", "协调者：统计跨股稳健因子", phase="合并", method="coordinator",
                metrics={"有效股": len(avail), "最常见最佳因子": (consensus[0] if consensus else None),
                         "占比": (round(consensus[1] / len(avail), 2) if consensus and avail else None)})
    return {"mode": "stocks", "n_workers": len(syms), "stocks": results,
            "consensus_factor": (consensus[0] if consensus else None),
            "consensus_share": (round(consensus[1] / len(avail), 3) if consensus and avail else None)}


def run_swarm(cfg: AppConfig, mode: str = "factors", goal: str = "", start: str = "2025-06-01",
              end: str = "2025-07-31", symbols: list[str] | None = None, n_workers: int = 4,
              use_llm: bool = True, model: str | None = None, run_id: str | None = None) -> str:
    import os

    from alphaforge.kernel.runtime.artifacts import RUNS_DIR, RunWriter

    run_id = run_id or f"swarm_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
    writer = RunWriter(run_id)
    sink = events.EventSink(RUNS_DIR / run_id / "events.jsonl")
    events.set_sink(sink)
    events.set_current_run(run_id)   # 协调者线程绑定，使主线程 build_panel 数据加载可协作式取消
    llm.set_llm_mode(os.environ.get("ALPHAFORGE_LLM_MODE", cfg.agent.llm_mode))   # 双轨 LLM（B-3）
    provider = cfg.agent.provider if use_llm else "offline"
    mdl = model or cfg.agent.react_model
    try:
        events.emit("phase", "Agent Swarm 启动", phase="规划", level="good",
                    thinking=goal or ("派出子代理并行找因子组合策略" if mode == "factors" else "派出子代理并行分析多只股票"),
                    detail=f"模式 {mode} · 工人 {n_workers} · 调度 {provider}" + (f" · 模型 {mdl}" if use_llm else ""))
        if mode == "stocks":
            body = _swarm_stocks(cfg, goal, start, end, symbols, n_workers, writer, run_id=run_id)
        else:
            body = _swarm_factors(cfg, goal, start, end, symbols, n_workers, use_llm and llm.available(provider), mdl, writer, run_id=run_id)
        run = {"kind": "swarm", "run_id": run_id, "created": _dt.datetime.now().isoformat(timespec="seconds"),
               "mode": mode, "goal": goal, "range": [start, end], "resolution": cfg.resolution,
               "provider": provider, "used_llm": bool(use_llm and llm.available(provider)),
               "model": mdl if use_llm else "", **body,
               "caveat": "工人只在 train/val 自检；封闭段由协调者仅评估一次。net/成本/中性化口径沿用主系统。"}
        writer.write("swarm_run", run)
        writer.write_index({"created": _dt.datetime.now().isoformat(timespec="seconds"),
                            "summary": {"kind": "swarm", "mode": mode, "range": [start, end],
                                        "resolution": cfg.resolution, "n_workers": body.get("n_workers")},
                            "artifacts": ["swarm_run"]})
        events.emit("phase", "Swarm 完成", phase="完成", level="good")
        log.info("=== Swarm 完成：runs/%s ===", run_id)
        return run_id
    finally:
        events.set_sink(None)
        events.set_current_run(None)
