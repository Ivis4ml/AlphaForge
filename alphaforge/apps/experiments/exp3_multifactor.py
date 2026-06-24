"""实验三 · 多因子组合与大模型新因子的边际收益。

对已有因子集做横截面回归取残差，评估大模型新挖因子在残差上的独立贡献
（残差增量 IC / ICIR）；并用留一法看组合后超额收益增量。
题材扩散类信息须经 PIT 快照接入（当前缺，留接口）。
"""

from __future__ import annotations

import pandas as pd

from alphaforge.config import AgentConfig, AppConfig
from alphaforge.core.factors import dsl
from alphaforge.core.factors.normalize import standardize_cross_section
from alphaforge.core.factors.registry import FactorRegistry, FactorSpec
from alphaforge.core.utils import get_logger
from alphaforge.kernel.io import events
from alphaforge.kernel.runtime.combine import (
    combine_equal_z,
    evaluate_factor_ic,
    residual_increment,
)
from alphaforge.kernel.search.prescreen import prescreen
from alphaforge.kernel.subagents import proposer
from alphaforge.market import get_market

log = get_logger("alphaforge.exp3")


def _settlement(panel: pd.DataFrame, cfg: AppConfig, rep_buy: str, rep_sell: str):
    """据市场规格派生 T+0 结算锚点；面板为空时回落次日口径 (None, None)。"""
    if panel is None or not len(panel):
        return None, None
    spec = get_market(cfg.market.market_id)
    plan = spec.calendar.settlement_anchor(sorted(panel["trade_date"].unique().tolist()), rep_buy, rep_sell)
    return plan.sell_date_map, plan.sell_minute


class _FactorSearch:
    """忠实移植自 ``mfa.agent.loop.FactorSearchAgent``（AlphaForge 未单独移植 loop 模块）。

    用 proposer 提议变体、prescreen 预筛、evaluate_factor_ic 打分（结算锚点经 sell_date_map /
    sell_minute 注入美股 T+0），把超过母因子的候选登记为新因子供下一轮复合搜寻。
    """

    def __init__(self, agent_cfg: AgentConfig, buy_time: str, sell_time: str,
                 sell_date_map: dict | None, sell_minute: str | None):
        self.cfg = agent_cfg
        self.buy_time = buy_time
        self.sell_time = sell_time
        self.sell_date_map = sell_date_map
        self.sell_minute = sell_minute

    def _ic(self, panel: pd.DataFrame, col: str) -> dict:
        return evaluate_factor_ic(panel, col, self.buy_time, self.sell_time,
                                  sell_date_map=self.sell_date_map, sell_minute=self.sell_minute)

    def _add_candidate_column(self, panel: pd.DataFrame, cand: dict) -> str | None:
        col = f"cand__{cand['candidate_id']}"
        if col in panel.columns:
            return col + "_z"
        try:
            raw = dsl.evaluate(cand["dsl_spec"], panel)
            panel[col] = pd.to_numeric(raw, errors="coerce")
            panel[col + "_z"] = standardize_cross_section(panel, col)
        except Exception as e:  # noqa: BLE001
            log.warning("候选 %s 求值失败：%s", cand["candidate_id"], e)
            return None
        return col + "_z"

    def _register_candidate(self, registry: FactorRegistry, c: dict, parent_spec: FactorSpec) -> None:
        """把发现的候选登记为新因子规格，使其可作为下一轮种子（搜寻在发现上复合）。"""
        if c["candidate_id"] in registry:
            return
        spec = FactorSpec(
            factor_id=c["candidate_id"], category=c.get("category", parent_spec.category),
            horizon_class=c.get("horizon_class", parent_spec.horizon_class), lookback=parent_spec.lookback,
            required_fields=(), formula=c["formula"], mechanism=c.get("mechanism", ""),
            default_direction=1, origin="llm_variant",
        )
        registry.register(spec, lambda df, s=c["dsl_spec"]: dsl.evaluate(s, df))

    def search(self, panel: pd.DataFrame, registry: FactorRegistry, base_factor_cols: list[str],
               max_rounds: int | None = None, mode: str = "search", n_seeds: int = 3) -> dict:
        max_rounds = max_rounds if max_rounds is not None else self.cfg.max_rounds
        if mode == "no_feedback":
            max_rounds = 1
        panel = panel.copy()

        # 基因子 IC 打分
        base_scores = []
        for fid in registry.ids():
            zc = fid + "_z"
            col = zc if zc in panel.columns else fid
            if col not in panel.columns:
                continue
            ic = self._ic(panel, col)
            base_scores.append({"factor_id": fid, "col": col, "rank_ic": ic["rank_ic"], "icir": ic["icir"]})
        base_scores = [s for s in base_scores if s["rank_ic"] is not None]
        base_scores.sort(key=lambda s: abs(s["rank_ic"]), reverse=True)
        seeds = base_scores[:n_seeds]

        rounds_log = []
        discovered: list[dict] = []
        # 去重对象 = 已发现的因子（避免重复发现），而非整个基因子库。
        discovered_cols: list[str] = []
        for rnd in range(max_rounds):
            events.emit("think", f"第 {rnd + 1}/{max_rounds} 轮搜寻", phase="搜寻 Agent",
                        thinking="基于当前种子提议变体，预筛后评估 IC，留下超过母因子的候选作为下一轮种子。",
                        detail="种子：" + "、".join(s["factor_id"] for s in seeds))
            round_entry = {"round": rnd + 1, "candidates": []}
            for seed in seeds:
                spec = registry.spec(seed["factor_id"])
                cands = proposer.propose(spec, self.cfg.candidates_per_round, self.cfg)
                cands = prescreen(cands, panel, discovered_cols)
                for c in cands:
                    rec = {"candidate_id": c["candidate_id"], "base": c["base"], "formula": c["formula"],
                           "mechanism": c["mechanism"], "origin": c["origin"], "prescreen": c["prescreen"]}
                    if c["prescreen"]["pass"]:
                        zcol = self._add_candidate_column(panel, c)
                        if zcol:
                            ic = self._ic(panel, zcol)
                            rec.update({"rank_ic": ic["rank_ic"], "icir": ic["icir"], "col": zcol})
                            parent_ic = abs(seed["rank_ic"])
                            rec["beats_parent"] = bool(ic["rank_ic"] is not None and abs(ic["rank_ic"]) > parent_ic)
                            if rec.get("rank_ic") is not None:
                                # 把发现的候选登记为新因子规格，使其可作为下一轮种子（搜寻可在发现上复合）
                                self._register_candidate(registry, c, spec)
                                discovered.append(rec)
                                discovered_cols.append(zcol)   # 后续候选与已发现因子去重
                    round_entry["candidates"].append(rec)
            rounds_log.append(round_entry)
            feasible = [r for r in round_entry["candidates"] if r.get("rank_ic") is not None]
            best_this = max(feasible, key=lambda r: abs(r["rank_ic"]), default=None)
            events.emit("result", f"第 {rnd + 1} 轮完成", phase="搜寻 Agent",
                        metrics={"可行候选数": len(feasible),
                                 "本轮最优": (best_this or {}).get("candidate_id"),
                                 "RankIC": (best_this or {}).get("rank_ic"),
                                 "超过母因子": (best_this or {}).get("beats_parent")})
            if mode == "search":
                # 用反馈：把本轮最优、且已登记为新因子的变体作为下一轮种子（按其自身 id 与 IC）
                feas = [r for r in round_entry["candidates"]
                        if r.get("rank_ic") is not None and r["candidate_id"] in registry]
                feas.sort(key=lambda r: abs(r["rank_ic"]), reverse=True)
                new_seeds = [{"factor_id": r["candidate_id"], "col": r["col"], "rank_ic": r["rank_ic"]} for r in feas[:n_seeds]]
                seeds = new_seeds or seeds

        # 组合：基因子 top-K + 最优新因子
        discovered.sort(key=lambda r: abs(r.get("rank_ic") or 0), reverse=True)
        best_new = discovered[0] if discovered else None
        top_base_cols = [s["col"] for s in base_scores[:5]]
        combine_cols = top_base_cols + ([best_new["col"]] if best_new else [])
        # 方向归一：负 IC 因子取反后再等权合成，否则正负相消（审查发现修复）
        directions = {s["col"]: (1 if (s["rank_ic"] or 0) >= 0 else -1) for s in base_scores}
        if best_new:
            directions[best_new["col"]] = 1 if (best_new.get("rank_ic") or 0) >= 0 else -1
        panel["__combined"] = combine_equal_z(panel, combine_cols, directions)
        combined_ic = self._ic(panel, "__combined")

        marginal = None
        if best_new:
            marginal = residual_increment(panel, top_base_cols, best_new["col"], self.buy_time, self.sell_time)

        return {
            "mode": mode,
            "provider": self.cfg.provider,
            "eval_combo": {"buy_time": self.buy_time, "sell_time": self.sell_time},
            "base_top": base_scores[:8],
            "rounds": rounds_log,
            "best_new_factor": best_new,
            "combined": {"cols": combine_cols, "ic": combined_ic},
            "marginal_contribution": marginal,
            "n_discovered": len(discovered),
        }


def run_exp3(panel: pd.DataFrame, registry: FactorRegistry, cfg: AppConfig,
             buy_time: str = "10:00", sell_time: str = "14:45") -> dict:
    if panel is None or not len(panel):
        return {"experiment": "exp3_multifactor", "note": "空面板，无法搜寻与回归。", "base_set": []}
    panel = panel.copy()
    sell_date_map, sell_minute = _settlement(panel, cfg, buy_time, sell_time)
    base_factor_cols = [fid + "_z" for fid in registry.ids() if (fid + "_z") in panel.columns]

    # 1) 用搜寻 Agent 挖一个新因子（search 模式，允许反馈做发现）
    agent = _FactorSearch(cfg.agent, buy_time, sell_time, sell_date_map, sell_minute)
    search = agent.search(panel, registry, base_factor_cols, max_rounds=cfg.agent.max_rounds, mode="search")

    # 2) 取基因子集 top-K 作为已有集合
    base_scores = sorted(search["base_top"], key=lambda s: abs(s["rank_ic"] or 0), reverse=True)
    base_set = [s["col"] for s in base_scores[:5]]
    # 方向归一：负 IC 因子取反后再合成（审查发现修复）
    directions = {s["col"]: (1 if (s["rank_ic"] or 0) >= 0 else -1) for s in base_scores}

    # 3) 新因子残差增量
    marginal = search.get("marginal_contribution")

    # 4) 留一法：组合(全部) vs 组合(去掉每个因子)
    full_combined = combine_equal_z(panel.assign(), base_set, directions)
    panel["__full"] = full_combined
    full_ic = evaluate_factor_ic(panel, "__full", buy_time, sell_time,
                                 sell_date_map=sell_date_map, sell_minute=sell_minute)
    loo = []
    for c in base_set:
        sub = [x for x in base_set if x != c]
        panel["__loo"] = combine_equal_z(panel, sub, directions)
        ic = evaluate_factor_ic(panel, "__loo", buy_time, sell_time,
                                sell_date_map=sell_date_map, sell_minute=sell_minute)
        loo.append({"removed": c, "combined_ic_without": ic["rank_ic"],
                    "delta_vs_full": None if (ic["rank_ic"] is None or full_ic["rank_ic"] is None)
                    else round(abs(full_ic["rank_ic"]) - abs(ic["rank_ic"]), 6)})

    return {
        "experiment": "exp3_multifactor",
        "eval_combo": {"buy_time": buy_time, "sell_time": sell_time},
        "settlement": {"mode": "T+0" if sell_date_map is not None else "next_day", "sell_minute": sell_minute},
        "base_set": base_set,
        "full_combined_ic": full_ic,
        "best_new_factor": search.get("best_new_factor"),
        "marginal_contribution": marginal,
        "leave_one_out": loo,
        "theme_diffusion_note": "题材扩散信息须经舆情 PIT 快照接入，历史段不可训练；当前数据缺，仅留接口。",
    }
