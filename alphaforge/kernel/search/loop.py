"""因子搜寻 Agent 主循环（技术规格 §11 生命周期；§13 action space）。

流程：评估基因子 → 选种子 → 提议变体 → 预筛 → 评估 → 留优 → 迭代 → 组合。
模式：
- "search"：允许用评估反馈迭代，做一般性因子发现与组合（自身可进一步组合）。
- "no_feedback"：实验一协议——仅凭经济逻辑改进，不看回测结果迭代，改进后只评估一次。
"""

from __future__ import annotations

import pandas as pd

from alphaforge.config import AgentConfig
from alphaforge.core.factors import dsl
from alphaforge.core.factors.normalize import standardize_cross_section
from alphaforge.core.factors.registry import FactorRegistry, FactorSpec
from alphaforge.core.utils import get_logger
from alphaforge.kernel.io import emit
from alphaforge.kernel.runtime.combine import (
    combine_equal_z,
    evaluate_factor_ic,
    residual_increment,
)
from alphaforge.kernel.search.prescreen import prescreen
from alphaforge.kernel.subagents import proposer

log = get_logger("alphaforge.kernel.search.loop")


class FactorSearchAgent:
    def __init__(self, agent_cfg: AgentConfig, buy_time: str = "10:00", sell_time: str = "14:45",
                 sell_date_map: dict[str, str] | None = None, sell_minute: str | None = None):
        self.cfg = agent_cfg
        self.buy_time = buy_time
        self.sell_time = sell_time
        # 结算锚点泛化：sell_date_map（买入交易日 -> 卖出交易日）/ sell_minute 透传给 IC 评估口径；
        # 为 None 时 combine.evaluate_factor_ic 回落到次日同点（next_day）默认。流水线传入美股 T+0 结算。
        self.sell_date_map = sell_date_map
        self.sell_minute = sell_minute

    def _eval_ic(self, panel: pd.DataFrame, col: str) -> dict:
        """单因子 IC 评估的统一出口：透传结算锚点（sell_date_map/sell_minute），None 时回落次日同点。"""
        return evaluate_factor_ic(panel, col, self.buy_time, self.sell_time,
                                  sell_date_map=self.sell_date_map, sell_minute=self.sell_minute)

    def _add_candidate_column(self, panel: pd.DataFrame, cand: dict) -> str | None:
        col = f"cand__{cand['candidate_id']}"
        if col in panel.columns:
            return col
        try:
            raw = dsl.evaluate(cand["dsl_spec"], panel)
            panel[col] = pd.to_numeric(raw, errors="coerce")
            panel[col + "_z"] = standardize_cross_section(panel, col)
        except Exception as e:  # noqa: BLE001
            log.warning("候选 %s 求值失败：%s", cand["candidate_id"], e)
            return None
        return col + "_z"

    def _register_candidate(self, registry: FactorRegistry, c: dict, parent_spec) -> None:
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
            ic = self._eval_ic(panel, col)
            base_scores.append({"factor_id": fid, "col": col, "rank_ic": ic["rank_ic"], "icir": ic["icir"]})
        base_scores = [s for s in base_scores if s["rank_ic"] is not None]
        base_scores.sort(key=lambda s: abs(s["rank_ic"]), reverse=True)
        seeds = base_scores[:n_seeds]

        rounds_log = []
        discovered: list[dict] = []
        # 去重对象 = 已发现的因子（避免重复发现），而非整个基因子库。
        # 变体本就与母因子相似,若拿基库去重会把"改进母因子"的候选全毙掉 → 0 发现（修复 4→0）。
        discovered_cols: list[str] = []
        for rnd in range(max_rounds):
            emit("think", f"第 {rnd + 1}/{max_rounds} 轮搜寻", phase="搜寻 Agent",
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
                            ic = self._eval_ic(panel, zcol)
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
            emit("result", f"第 {rnd + 1} 轮完成", phase="搜寻 Agent",
                 metrics={"可行候选数": len(feasible),
                          "本轮最优": (best_this or {}).get("candidate_id"),
                          "RankIC": (best_this or {}).get("rank_ic"),
                          "超过母因子": (best_this or {}).get("beats_parent")})
            if mode == "search":
                # 用反馈：把本轮最优、且已登记为新因子的变体作为下一轮种子（按其自身 id 与 IC，不再与母因子混淆）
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
        combined_ic = self._eval_ic(panel, "__combined")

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
