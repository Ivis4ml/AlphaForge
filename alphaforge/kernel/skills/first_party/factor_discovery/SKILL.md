---
name: factor_discovery            # 全局唯一标识，registry 主键
version: 1.3.0                     # 口径或护栏变更须升 major
kind: workflow                    # workflow | tool-bundle
owner: first-party                # first-party | third-party（信任层级）
description: 密封因子发现循环：research 段提因子，holdout 仅评估一次
triggers: { intents: [找新因子, discover factors], preconditions: [panel 已构建] }
inputs:                           # 只暴露与口径无关的研究参数
  - { name: n_trials, type: int, default: 8 }
  - { name: candidates_per_call, type: int, default: 4 }
outputs: [discovery_cards, sealed_results]
caliber: { ref: caliber@2.1, ic_method: "RankIC; Newey-West HAC", sealed_protocol: physical_split }
guardrails:
  data_segments: [research]       # 可见段；holdout 由本体内部 physical_split 隔离
  touches_sealed: controlled      # never | controlled | forbidden（三方默认 forbidden）
  trial_budget: { source: discovery, planned: 8 }   # 预扣 TrialCounter（搜索型计入 DSR 分母）
  pit_required: true
  no_lookahead: true
  data_gap_policy: annotate
required_data: { columns: [close_adj, buy_ok, sell_ok, is_tradable, session_bucket] }
required_mcp: [{ server: Alpha Vantage, endpoints: [LISTING_STATUS], mode: read-only, pit: required }]
calls_skills: [group_search]      # 构成可静态校验的 Skill DAG（权限单调不增）
---

# factor_discovery

密封因子发现循环。research 段用编辑器 / 离线先验提出候选因子，train/val 一致性筛选后，
最终封闭段（holdout）经 `sealed_eval_once` 仅评估一次（需 `sealed_eval` 能力令牌）。
搜索型：每生成一个候选计入全局 `TrialCounter`，DSR 用 `max(planned, realized)` 做多重检验紧缩。

包装入口：`alphaforge.kernel.search.discovery.run_discovery`。本技能是其配方层，不重实现发现逻辑。
