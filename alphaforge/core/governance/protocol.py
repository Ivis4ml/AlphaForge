"""样本外协议对象化（M-5）：全局试验计数 + purged walk-forward + holdout 物理隔离。

三件事，把"避免过拟合"从纪律变成结构：
1. TrialCounter：贯穿 36 组合 / 搜寻 / 发现的全局试验计数对象，给 DSR 一个有据可查的
   n_trials（替代散落各处、易低估的 len(factor_ids)）。区分【计划预算 planned】（搜索空间大小，
   DSR 多重检验紧缩的正确分母）与【实际执行 realized】（真正跑过的试验，供审计核对）。
   线程安全：swarm 并行评估时多 worker 共享一个计数器。
2. purged_walk_forward：滚动 train→test 分折，train 与 test 之间留 embargo 隔离带。
   因标签是次日收益，相邻样本会跨越切点泄漏，embargo≥1 个交易日切断之。
3. physical_split：把面板按 sealed 起点物理切成 research / holdout 两块。发现循环只拿到
   research，holdout 在内存中就不可见，"LLM 永不接触封闭段"由此成为结构约束而非自觉纪律。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
import pandas as pd

from alphaforge.core.governance.sealed import evaluate_factor_ic


class TrialCounter:
    """全局试验计数对象（线程安全）。

    planned：a-priori 搜索空间大小，按来源分解；DSR 用其总和做多重检验紧缩。
    realized：实际执行的试验数，按来源分解；用于审计与计划值核对。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.planned: dict[str, int] = {}
        self.realized: dict[str, int] = {}

    def plan(self, source: str, n: int) -> None:
        with self._lock:
            self.planned[source] = self.planned.get(source, 0) + int(n)

    def add(self, source: str, n: int = 1) -> None:
        with self._lock:
            self.realized[source] = self.realized.get(source, 0) + int(n)

    @property
    def total(self) -> int:
        """DSR 用的 n_trials：取计划预算与实际执行的较大者（保守，不低估搜索空间）。"""
        with self._lock:
            return max(sum(self.planned.values()), sum(self.realized.values()), 1)

    def as_dict(self) -> dict:
        with self._lock:
            return {
                "n_trials": max(sum(self.planned.values()), sum(self.realized.values()), 1),
                "planned_total": sum(self.planned.values()),
                "realized_total": sum(self.realized.values()),
                "planned": dict(self.planned),
                "realized": dict(self.realized),
            }


def plan_budget(counter: TrialCounter, cfg, n_factors: int) -> None:
    """把全链路 a-priori 搜索预算登记到计数器（顾问 I-2：替代严重低估的 len(factor_ids)）。"""
    n_bt = len(cfg.backtest.buy_times(cfg.resolution))
    top_q = getattr(cfg.backtest, "top_quantiles", None) or [1]
    per_factor = n_bt * n_bt * max(1, len(top_q))   # 6×6×3=108 组合
    counter.plan("single_factor_combos", n_factors * per_factor)
    counter.plan("agent_search", cfg.agent.max_rounds * cfg.agent.candidates_per_round * 3)
    counter.plan("discovery", cfg.agent.discovery_trials)
    # GRPO 组合搜索的 a-priori 预算：以候选硬上限为准（pipeline._group_combo 单模式 300、both 模式 150+150=300），
    # 与实跑 max_rounds=50 一致；不再用 cfg.agent.max_rounds(偏小) 低估该来源的计划试验数。
    counter.plan("group_search", 300)


@dataclass(frozen=True)
class Fold:
    train: tuple[str, str]
    test: tuple[str, str]

    def as_dict(self) -> dict:
        return {"train": list(self.train), "test": list(self.test)}


def purged_walk_forward(dates: list[str], n_folds: int = 4, embargo: int = 1,
                        min_train: int = 10) -> list[Fold]:
    """滚动扩窗 walk-forward 分折，train 与 test 间留 embargo 隔离带。

    第 i 折：train = [d0, split_i − embargo)，test = [split_i, split_{i+1})。
    embargo 切断次日标签跨切点的泄漏；扩窗（train 从头累积）符合在线研究的真实时序。
    """
    ds = sorted(dates)
    n = len(ds)
    if n < min_train + n_folds + embargo + 1:
        return []
    test_start0 = max(min_train + embargo, n - n_folds * max(1, (n - min_train - embargo) // max(1, n_folds)))
    # 把 [test_start0, n) 等分为 n_folds 段作为各折 test
    bounds = np.linspace(test_start0, n, n_folds + 1).astype(int)
    folds: list[Fold] = []
    for i in range(n_folds):
        ts, te = int(bounds[i]), int(bounds[i + 1])
        if te - ts < 1:
            continue
        tr_end = ts - embargo
        if tr_end <= min_train:
            continue
        folds.append(Fold(train=(ds[0], ds[tr_end - 1]), test=(ds[ts], ds[te - 1])))
    return folds


def physical_split(panel: pd.DataFrame, sealed_lo: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """按 sealed 起点把面板物理切成 (research, holdout)。

    research = trade_date < sealed_lo；holdout = trade_date >= sealed_lo。返回独立副本，
    发现循环只持有 research，holdout 不进入其作用域。
    """
    research = panel[panel["trade_date"] < sealed_lo].copy()
    holdout = panel[panel["trade_date"] >= sealed_lo].copy()
    return research, holdout


def walk_forward_ic(panel: pd.DataFrame, factor_col: str, buy_time: str, sell_time: str,
                    n_folds: int = 4, embargo: int = 1, fwd_frame: pd.DataFrame | None = None) -> dict:
    """对单因子做 purged walk-forward 的样本外 IC 评估（OOS 稳健性诊断）。

    每折在 train 段不做拟合（因子是确定式公式，无参可调），直接报 test 段 RankIC；
    汇总 OOS IC 均值、为正占比、与符号一致性，比单一 sealed 窗口更能反映稳定性。

    fwd_frame：可选的【全面板预计算前向收益帧】（trade_date/symbol/fwd_ret/buy_ok）。提供时，
    各折不再 evaluate_factor_ic→_forward_ret_frame 重算前向，而是把该帧切到折 test 窗并把折内
    末日 fwd_ret 置 NaN（折内末日无折内次日，复现 per-fold next_map 的边界），再按因子算 IC。
    数值与逐折重算逐元素一致（已验证）；仅作性能优化，不改口径。默认 None 时走原逐折重算路径。
    """
    dates = sorted(panel["trade_date"].unique())
    folds = purged_walk_forward(dates, n_folds, embargo)
    if not folds:
        return {"n_folds": 0, "oos_ic_mean": None, "folds": [], "note": "交易日不足以分折"}
    from alphaforge.core.governance.sealed import _ic_from_fwd
    rows = []
    for f in folds:
        sub = panel[(panel["trade_date"] >= f.test[0]) & (panel["trade_date"] <= f.test[1])]
        if sub.empty:
            ic = None
        elif fwd_frame is not None:
            td = fwd_frame["trade_date"]
            fsl = fwd_frame[(td >= f.test[0]) & (td <= f.test[1])].copy()
            fsl.loc[fsl["trade_date"] == f.test[1], "fwd_ret"] = np.nan   # 折内末日无折内次日
            ic = _ic_from_fwd(sub, factor_col, fsl, buy_time)["rank_ic"]
        else:
            ic = evaluate_factor_ic(sub, factor_col, buy_time, sell_time)["rank_ic"]
        rows.append({**f.as_dict(), "test_ic": None if ic is None else round(float(ic), 5)})
    ics = [r["test_ic"] for r in rows if r["test_ic"] is not None]
    if not ics:
        return {"n_folds": len(folds), "oos_ic_mean": None, "folds": rows, "embargo": embargo}
    mean_ic = float(np.mean(ics))
    return {
        "n_folds": len(folds), "embargo": embargo,
        "oos_ic_mean": round(mean_ic, 5),
        "oos_ic_positive_ratio": round(float(np.mean([1.0 if v > 0 else 0.0 for v in ics])), 3),
        "oos_sign_consistency": round(float(np.mean([1.0 if np.sign(v) == np.sign(mean_ic) else 0.0 for v in ics])), 3),
        "folds": rows,
        "note": "purged walk-forward（扩窗 + embargo 隔离次日标签泄漏）；因子为确定式公式，test 段直接评估。",
    }
