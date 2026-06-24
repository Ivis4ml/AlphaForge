// All TypeScript types derived from real JSON artifacts in runs/run_validate/

export interface RunSummary {
  run_id: string;
  title?: string;
  kind?: string;
  symbol?: string;
  verdict_level?: string;
  has_events?: boolean;
  range?: [string, string];
  resolution?: string;
  caliber_version?: string;
  n_symbols?: number;
  n_days?: number;
  n_factors?: number;
  top_factor?: string;
  created?: string;
  status?: string;     // done | running | queued | error（合并在途任务后）
  running?: boolean;   // 运行中/排队中：供选择器显示标记并可切回
  advisor_verdict?: 'pass' | 'watch' | 'fail';   // R11：随运行写入摘要的交叉评审裁决，选择器显示徽章
  advisor_score?: number;
}

export interface Manifest {
  run_id: string;
  created: string;
  caliber_version: string;
  reference_doc?: string;
  seed?: number;
  resolution: string;
  range: [string, string];
  data_meta: {
    caliber_version: string;
    reference_doc?: string;
    resolution: string;
    range: [string, string];
    trading_days_in_range: number;
    minute_days_available: number;
    minute_days_missing: number;
    missing_dates_sample: string[];
    universe: { mode: string; final_count: number };
    n_symbols: number;
    n_rows: number;
    minute_grid: string[];
  };
  buy_times: string[];
  top_quantiles: number[];
  caveat: string;
  open_decisions: Record<string, unknown>;
}

export interface DataQualityCheck {
  name: string;
  value: number;
  threshold: number;
  pass: boolean;
  severity: string;
  note: string;
}

export interface DataQuality {
  n_rows: number;
  n_symbols: number;
  n_days: number;
  grid_size: number;
  minute_days_missing: number;
  missing_dates_sample: string[];
  checks: DataQualityCheck[];
  ok: boolean;
}

export interface FactorMeta {
  factor_id: string;
  category: string;
  horizon_class: string;
  lookback: number;
  required_fields?: string[];
  formula: string;
  mechanism: string;
  default_direction: number;
  risk_tag: string;
  source?: string;
  version?: string;
  origin?: string;
}

export interface Factors {
  metadata: FactorMeta[];
  n_factors: number;
  action_space_note?: string;
}

export interface ICTableRow {
  rank_ic: number;
  pearson_ic: number;
  icir: number;
  ic_positive_ratio: number;
  abs_ic_mean: number;
  ic_tstat: number;
  n_periods: number;
  buy_time: string;
  sell_time: string;
}

export interface ICTimeSeriesPoint {
  trade_date: string;
  rank_ic: number;
  pearson_ic: number;
  n: number;
}

export interface Heatmap {
  buy_times: string[];
  sell_times: string[];
  matrix: (number | null)[][];
  value_key?: string;
  top_quantile?: number;
}

export interface FactorDetail {
  meta: FactorMeta;
  overall: {
    rank_ic_mean: number;
    icir_mean: number;
    abs_ic_mean: number;
  };
  ic_table: ICTableRow[];
  ic_timeseries_repr: ICTimeSeriesPoint[];
  heatmaps: {
    return_top10: Heatmap;
    return_top5: Heatmap;
    return_top1: Heatmap;
    ic: Heatmap;
  };
  period_ic?: Record<string, number>;
  combo_summary?: unknown;
}

export interface RankingEntry {
  factor_id: string;
  category: string;
  horizon_class: string;
  rank_ic: number;
  icir: number;
}

export interface SingleFactor {
  ranking?: RankingEntry[];
  factors: Record<string, FactorDetail>;
  caveat?: string;
}

export interface GovernanceResult {
  error?: string;
  no_lookahead?: {
    all_pass: boolean;
    results: Array<{ factor_id: string; pass: boolean; max_diff: number }>;
  };
  fdr?: {
    n: number;
    n_significant: number;
    threshold: number;
    tstats: Array<{ factor_id: string; ic_tstat: number; p_value: number }>;
  };
  dsr?: Array<{ factor_id: string; dsr: number; sharpe0: number; pass: boolean }>;
  pbo?: { pbo: number | null; pass: boolean };
  registry_summary?: unknown;
  n_trials_global?: number;
  trial_counter?: {
    n_trials: number;
    planned_total: number;
    realized_total: number;
    planned: Record<string, number>;
    realized: Record<string, number>;
  };
  oos_walk_forward?: {
    factor?: string;
    n_folds: number;
    embargo?: number;
    oos_ic_mean: number | null;
    oos_ic_positive_ratio?: number;
    oos_sign_consistency?: number;
    folds?: Array<{ train: [string, string]; test: [string, string]; test_ic: number | null }>;
    note?: string;
  };
  gated_top_factors?: string[];
  n_gated?: number;
}

export interface AgentCandidate {
  candidate_id: string;
  base: string;
  formula: string;
  mechanism: string;
  origin: string;
  prescreen: { pass: boolean; reasons: string[]; max_abs_corr_existing?: number };
  rank_ic: number;
  icir: number;
  col: string;
  beats_parent: boolean;
}

export interface AgentSearch {
  mode: string;
  provider: string;
  eval_combo: { buy_time: string; sell_time: string };
  base_top: Array<{ factor_id: string; col: string; rank_ic: number; icir: number }>;
  rounds: Array<{ round: number; candidates: AgentCandidate[] }>;
  best_new_factor: AgentCandidate | null;
  combined?: { cols: string[]; ic: unknown };
  marginal_contribution?: {
    new_factor: string;
    base_factors: string[];
    raw_rank_ic: number;
    residual_rank_ic: number;
    increment?: number;
    residual_icir: number;
  };
  n_discovered?: number;
}

export interface Exp1Result {
  factor_id: string;
  formula: string;
  before_ic: Record<string, number>;
  variants: Array<{
    candidate_id: string;
    base: string;
    formula: string;
    mechanism: string;
    after_ic: Record<string, number>;
    delta_full: Record<string, number>;
  }>;
}

export interface Exp1 {
  experiment: string;
  protocol: string;
  provider: string;
  ic_threshold: number;
  periods: string[];
  eval_combo: { buy_time: string; sell_time: string };
  n_selected: number;
  results: Exp1Result[];
}

export interface Exp2Comparison {
  factor_id: string;
  kind?: 'single' | 'combo';   // combo = GRPO/MCTS 找到的组合
  src?: string;                // 组合来源：GRPO | MCTS
  op?: string;
  top_quantile: number;
  fixed_mean_return: number | null;
  dynamic_mean_return: number | null;
  dynamic_sharpe: number | null;
  rule_mix: { time_stop: number; take_profit: number; stop_loss: number } | null;
  delta: number | null;
}

export interface Exp2 {
  experiment: string;
  exit_params: Record<string, unknown>;
  buy_time: string;
  baseline_sell_time: string;
  comparison: Exp2Comparison[];
}

export interface Exp3 {
  experiment: string;
  eval_combo: { buy_time: string; sell_time: string };
  base_set: string[];
  full_combined_ic: {
    rank_ic: number;
    pearson_ic: number;
    icir: number;
    ic_positive_ratio: number;
    abs_ic_mean: number;
    ic_tstat: number;
    n_periods: number;
  };
  best_new_factor: AgentCandidate | null;
  marginal_contribution: {
    new_factor: string;
    base_factors: string[];
    raw_rank_ic: number;
    residual_rank_ic: number;
    increment?: number;
    residual_icir: number;
  } | null;
  leave_one_out: Array<{
    removed: string;
    combined_ic_without: number | null;
    delta_vs_full: number | null;
  }>;
  theme_diffusion_note?: string;
}

export interface ThemeSeries {
  dates: string[];
  news_count: number[];
  sentiment_intensity: number[];
}

export interface Exp4 {
  experiment: string;
  available: boolean;
  coverage?: { dir: string; n_files: number; first: string; last: string };
  range?: [string, string];
  themes?: string[];
  n_records?: number;
  theme_summary?: Record<string, { n_days: number; total_news: number; avg_intensity: number }>;
  scaling_law?: {
    available: boolean;
    themes: Record<string, { series: ThemeSeries; scaling_corr_curve?: unknown }>;
  };
  compliance_note?: string;
}

export interface Ablation {
  experiment: string;
  factor_id: string;
  eval_combo: { buy_time: string; sell_time: string };
  baseline: { rank_ic: number; top10_mean_return: number };
  ablations: Array<{
    ablation: string;
    desc: string;
    rank_ic: number;
    top10_mean_return: number;
    delta_rank_ic: number;
    delta_return: number;
  }>;
}

// ---- Discovery（LBG 式 LLM 因子发现，密封评估）----
export interface DiscoveryGate {
  invariant_pass: boolean;
  not_duplicate: boolean;
  val_significant: boolean;
  sign_matches: boolean;
  train_val_consistent: boolean;
  reason: string;
}

export type DiscoveryStatus =
  | 'proposed'
  | 'accepted'
  | 'rejected'
  | 'sealed_validated'
  | 'sealed_failed';

export interface DiscoveryTrial {
  candidate_id: string;
  formula: string;
  hypothesis: string;
  mechanism: string;
  expected_sign: number;
  train_ic: number | null;
  val_ic: number | null;
  status: DiscoveryStatus;
  gate: DiscoveryGate;
}

export interface AlphaCard {
  card_id: string;
  factor_id?: string;
  dsl_spec?: unknown;
  formula: string;
  hypothesis: string;
  mechanism: string;
  expected_sign: number;
  origin?: string;
  base?: string;
  train_ic: number | null;
  val_ic: number | null;
  sealed_ic: number | null;
  status: DiscoveryStatus;
  gate?: DiscoveryGate;
  provenance?: { provider?: string };
  created?: string;
}

// 多因子组合（贪心前向选择，密封段评估）
export type EnsembleStatus = 'ensemble_sealed_validated' | 'ensemble_sealed_failed';

export interface EnsembleConstituent {
  card_id: string;
  formula: string;
  expected_sign: number;
  marginal_val_ic: number | null;
}

export interface EnsembleTrajectoryPoint {
  added_card: string;
  n_factors: number;
  val_ic: number | null;
}

export interface Ensemble {
  method?: string;
  n_factors?: number;
  constituents?: EnsembleConstituent[];
  selection_trajectory?: EnsembleTrajectoryPoint[];
  train_ic?: number | null;
  val_ic?: number | null;
  sealed_ic?: number | null;
  status?: EnsembleStatus;
  best_single_sealed_abs_ic?: number | null;
  beats_best_single?: boolean | null;
}

// ---- 对抗 critic（B-2）----
export interface CritiqueObjection {
  check: string;
  severity: 'high' | 'medium' | 'low';
  detail: string;
}

export interface Critique {
  survives?: boolean;
  score?: number;
  n_high?: number;
  n_medium?: number;
  objections?: CritiqueObjection[];
  verdict?: string;
  llm?: { refuted: boolean; reason: string } | null;
  note?: string;
  // discovery 顶层会带 best_card / ensemble 子评
  best_card?: (Critique & { card_id?: string });
  ensemble?: Critique;
}

// ---- 统一工具层（B-1）----
export interface ToolkitTool {
  name: string;
  category: string;
  summary: string;
  used_by: string[];
}

export interface ToolkitInfo {
  tools: ToolkitTool[];
  caliber: Record<string, unknown>;
  llm_cache: { mode: string; hit: number; miss: number; live: number; write: number };
}

export interface Discovery {
  error?: string;
  provider?: string;
  used_llm?: boolean;
  ensemble?: Ensemble | null;
  windows?: {
    train: [string, string];
    val: [string, string];
    sealed: [string, string];
  };
  config?: {
    n_trials?: number;
    ic_threshold?: number;
    eval_combo?: { buy_time: string; sell_time: string };
  };
  physical_isolation?: {
    research_range: [string, string];
    holdout_range: [string, string];
    note?: string;
  };
  alpha_store?: {
    n_assets: number;
    n_sealed_validated: number;
    n_multi_run: number;
    n_annotated: number;
    by_status?: Record<string, number>;
    store_path?: string;
  } | null;
  critique?: Critique | null;
  seeds_top?: Array<{ factor_id: string; col?: string; train_ic: number }>;
  trials?: DiscoveryTrial[];
  alpha_cards?: AlphaCard[];
  sealed_results?: Array<{ card_id: string; sealed_ic: number | null; status: DiscoveryStatus }>;
  summary?: {
    n?: number;
    by_status?: Record<string, number>;
    n_sealed_validated?: number;
    n_trials?: number;
    n_accepted?: number;
    primary_metric_sealed_validated?: number;
    best_single_sealed_abs_ic?: number | null;
    ensemble_sealed_ic?: number | null;
    ensemble_beats_best_single?: boolean | null;
  };
  memory?: {
    tried_ids?: string[];
    notes?: string[];
    accepted?: string[];
    rejected?: string[];
  };
  caveat?: string;
}

// ---- 市场状态（regime timeline） ----
export interface DailyState {
  trade_date: string;
  market_ret?: number | null;
  breadth_up?: number | null;
  dispersion?: number | null;
  realized_vol?: number | null;
  vol_regime?: 'low_vol' | 'high_vol' | null;
  trend_regime?: 'up' | 'down' | 'range' | null;
}

export interface MarketState {
  error?: string;
  daily_state?: DailyState[];
  regime_conditioned_ic?: {
    factor?: string;
    by_vol_regime?: Record<string, { rank_ic_mean: number; n: number }>;
    by_trend_regime?: Record<string, { rank_ic_mean: number; n: number }>;
  };
  note?: string;
}

export interface Job {
  job_id: string;
  status: string;        // queued | running | done | error | cancelled
  started?: string;
  finished?: string;
  run_id?: string;
  error?: string;
  kind?: string;         // 缺省=全链路 pipeline；react | swarm | react-continue
  params?: Record<string, unknown>;
}

export interface ApiConfig {
  caliber_version: string;
  resolution: string;
  buy_times: string[];
  top_quantiles: number[];
  limit_ratios: unknown;
  universe_mode: string;
  benchmark: string;
  models?: Array<{ id: string; label: string }>;
  react_default_model?: string;
}

// ---- Agent 运行事件流（codex 式时间线）----
export type EventKind = 'phase' | 'think' | 'tool' | 'result' | 'gate' | 'artifact' | 'info' | 'warn';
export type EventLevel = 'info' | 'good' | 'warn' | 'bad';

export interface AgentEvent {
  seq: number;
  ts: string;
  kind: EventKind;
  title?: string;
  phase?: string;
  method?: string;
  thinking?: string;
  detail?: string;
  metrics?: Record<string, number | string | boolean | null>;
  artifact?: { type: string; ref: string;[k: string]: unknown };
  level?: EventLevel;
  worker?: number | string;
  worker_name?: string;        // 视角 Agent 名称（含 >6 的多样化副本，如「短期反转·2」），供星座节点显示
}

export interface EventsResponse {
  events: AgentEvent[];
  done: boolean;
  status: string;
  last_seq: number;
}

// ---- 组合构建（portfolio：score→权重 + 换手惩罚，M-4）----
export interface PortfolioPnl {
  mean_return: number | null;
  std: number | null;
  sharpe: number | null;
  cum_return: number | null;
  win_rate: number | null;
  n: number;
}

export interface PortfolioDaily {
  trade_date: string;
  n_holdings: number;
  gross_return: number | null;
  net_flat: number | null;
  net_realized: number | null;
  turnover: number;
  carry: number;
  eff_holdings: number | null;
}

export interface PortfolioSchemeSummary {
  gross: PortfolioPnl;
  net_flat: PortfolioPnl;
  net_realized: PortfolioPnl;
  mean_turnover: number;
  mean_carry: number;
  mean_eff_holdings: number | null;
}

export interface PortfolioScheme {
  scheme: string;
  n_days: number;
  summary: PortfolioSchemeSummary | null;
  daily: PortfolioDaily[];
  cross_avoids_roundtrip?: boolean;
  cost_caveat?: string;
}

export interface PortfolioCompareRow {
  scheme: string;
  gross_mean: number | null;
  net_flat_mean: number | null;
  net_realized_mean: number | null;
  net_realized_sharpe: number | null;
  mean_turnover: number | null;
  mean_eff_holdings: number | null;
}

export interface Portfolio {
  factor_id?: string;
  factor: string;
  mechanism?: string;
  formula?: string;
  buy_time: string;
  sell_time: string;
  top_quantile: number;
  direction: number;
  comparison: PortfolioCompareRow[];
  by_scheme: Record<string, PortfolioScheme>;
  baseline_note?: string;
  error?: string;
}

// ---- 组合构建 · GRPO 群体搜索（factor_combo，多目标 Pareto）----
export interface ComboObjectives {
  net_oos_ic: number;
  net_sharpe: number;
  nw_t: number;
  neg_max_dd: number;
  neg_turnover: number;
}

export interface ComboMetrics {
  net_oos_ic?: number | null;
  net_sharpe?: number | null;
  net_return?: number | null;
  nw_t?: number | null;
  max_drawdown?: number | null;
  turnover?: number | null;
  eff_holdings?: number | null;
  oos_sign_consistency?: number | null;
}

export interface ComboCandidate {
  id: string;
  factors: string[];
  scheme: string;
  lens?: string;
  op?: 'linear' | 'interact' | 'rankmix';
  signs?: Record<string, number>;
  coeffs?: Record<string, number>;
  rationale?: string;
  origin?: string;
  rank: number | null;
  advantage: number;
  crowding?: number;
  objectives: ComboObjectives;
  metrics?: ComboMetrics;
  sealed_ic?: number | null;
  significance?: Significance;
  significant?: boolean | null;
  sig_level?: 'good' | 'warn' | 'bad';
  critique?: { survives?: boolean; verdict?: string };
}

export interface ComboRound {
  round: number;
  n_proposed: number;
  n_valid: number;
  n_front: number;
  archive_front_size: number;
  new_to_archive: number;
  guidance: { prefer_families: string[]; avoid_families: string[]; promising_pairs: string[][]; notes: string };
  candidates: Array<{ id: string; factors: string[]; lens?: string; valid?: boolean; rank?: number | null; advantage?: number; net_oos_ic?: number | null; net_sharpe?: number | null }>;
  best_net_sharpe?: number | null;
}

// both 模式下每个搜索器（GRPO / MCTS）的完整明细：摘要数值 + 前沿组合 + 迭代轮次，
// 供前端分页各自渲染前沿表、Pareto 散点与迭代动画（用户：不要因 GRPO 更优就丢弃 MCTS 的结果）。
export interface ComboSearcherDetail {
  search_mode?: string;
  front_size?: number;
  best_net_sharpe?: number | null;
  rounds_run?: number;
  n_candidates?: number;
  pareto_front?: ComboCandidate[];
  rounds?: ComboRound[];
  config?: FactorCombo['config'];
  pool_size?: number;
  n_candidates_total?: number;
  caveat?: string;
}

export interface FactorCombo {
  error?: string;
  method?: string;
  objectives?: string[];
  objective_labels?: Record<string, string>;
  windows?: { train: [string, string]; val: [string, string]; sealed: [string, string] };
  pool_size?: number;
  seeds_top?: Array<{ factor_id: string; category: string; train_ic: number }>;
  config?: { max_rounds: number; per_lens: number; n_lenses: number; used_llm: boolean; model?: string; buy_time: string; sell_time: string; search_mode?: 'grpo' | 'grpo_mcts' | 'both'; reward_mode?: string; mcts_c_puct?: number; mcts_max_combo?: number; rounds_run?: number };
  rounds?: ComboRound[];
  pareto_front?: ComboCandidate[];
  archive_size?: number;
  sealed_eval?: Array<{ id: string; factors: string[]; sealed_ic: number | null }>;
  n_candidates_total?: number;
  comparison?: {
    grpo?: ComboSearcherDetail;
    grpo_mcts?: ComboSearcherDetail;
    winner?: string;
  };
  diagnostic?: {
    reason: string; n_candidates_evaluated: number; n_valid: number;
    train_days: number; val_days: number; sealed_days: number; min_required_days: number;
  } | null;
  caveat?: string;
}

// ---- 因子产出（factor_export：对外交付——卡片 + 完整可运行 Python + 对接 manifest）----
export interface FactorExportCard {
  name: string;
  kind: 'single' | 'combo';
  source: string;                 // single | GRPO | MCTS
  category?: string;
  op?: string;
  mechanism: string;
  formula?: string;
  direction?: number;
  lookback?: number;
  horizon_class?: string;
  factors?: string[];
  signs?: Record<string, number>;
  coeffs?: Record<string, number>;
  required_fields?: string[];
  gated?: boolean;
  metrics?: Record<string, number | null | boolean>;
  func_name: string;
  python_code: string;
  rust_code?: string | null;
  usage?: string;
}

export interface FactorExportManifestRow {
  name: string; label: string; kind: string; source: string;
  direction: number; top_quantile: number; call: string;
  required_columns: string[]; mechanism: string; signal: string;
}

export interface FactorExport {
  error?: string;
  single_factors: FactorExportCard[];
  grpo_combos: FactorExportCard[];
  mcts_combos: FactorExportCard[];
  module_filename: string;
  module_code: string;
  rust_filename?: string;
  rust_module?: string;
  manifest: {
    panel_schema: { row: string; required_columns_global: string[]; resolution?: string; caliber_version?: string };
    buy_time?: string; sell_time?: string; top_quantile?: number;
    factors: FactorExportManifestRow[];
    agent_adapter_example: string;
  };
  counts?: { single: number; grpo: number; mcts: number };
  caveat?: string;
}

// ---- 交易明细（trade_tape：买入→持有→次日卖出，驱动动画）----
export type SellStatus = 'normal' | 'postponed' | 'unfilled';

export interface TapePosition {
  symbol: string;
  name: string;
  rank_pct: number;
  buy_price: number | null;
  sell_price: number | null;
  ret: number | null;
  sell_status: SellStatus;
}

export interface TapeBlocked {
  symbol: string;
  name: string;
  reason: string;
}

export interface TradeDay {
  trade_date: string;
  sell_date: string | null;
  n_universe: number;
  n_blocked_buy: number;
  n_picked: number;
  n_sold: number;
  n_postponed: number;
  n_unfilled: number;
  portfolio_return: number | null;
  positions: TapePosition[];
  blocked_buy_examples: TapeBlocked[];
}

export interface TradeTape {
  error?: string;
  factor?: string;
  factor_id?: string;
  direction: number;
  buy_time: string;
  sell_time: string;
  top_quantile: number;
  sell_postpone: boolean;
  n_days: number;
  cost_bps?: number;
  overall: {
    mean_return: number | null;
    net_mean_return?: number | null;
    win_rate: number | null;
    net_win_rate?: number | null;
    avg_holdings: number | null;
    total_trades: number;
  };
  days: TradeDay[];
  mechanism?: string;
  formula?: string;
  caliber_version?: string;
  resolution?: string;
  caveat?: string;
  // 多策略选择卡（单因子 + GRPO 组合）；存在 tapes 时本对象是 bundle
  tapes?: Array<{ id: string; label: string; kind: 'single' | 'combo'; src?: string; tape: TradeTape }>;
  benchmark?: Array<{ trade_date: string; ret: number }>;   // 全池等权同口径基准（长仓市场暴露），区分因子超额与市场漂移
  primary_id?: string;
  primary_label?: string;
}

// ---- 回归显著性（Newey-West + Fama-MacBeth）----
export interface NWStat {
  mean: number | null;
  n: number;
  lag: number;
  se_simple: number | null;
  t_simple: number | null;
  p_simple: number | null;
  se_nw: number | null;
  t_nw: number | null;
  p_nw: number | null;
}

export interface FamaMacBeth {
  n_days: number;
  mean_beta: number | null;
  se_nw: number | null;
  t_nw: number | null;
  p_nw: number | null;
  t_simple: number | null;
  lag: number;
  avg_r2: number | null;
  beta_series: Array<{ trade_date: string; beta: number | null }>;
}

export interface Significance {
  error?: string;
  factor: string;
  buy_time: string;
  sell_time: string;
  rank_ic_nw: NWStat;
  fama_macbeth: FamaMacBeth;
  ic_distribution: (number | null)[];
  verdict: string;
  level: EventLevel;
  method_note: string;
}

// ---- 舆情 thinking 摘要 ----
export interface NewsTheme {
  theme: string;
  total_news: number;
  avg_sentiment: number;
  latest_sentiment: number;
  trend: string;
  spark: Array<{ date: string; count: number; sentiment: number }>;
}

export interface NewsHeadline {
  date: string;
  time: string;
  title: string;
  polarity: number;
  reads: number | null;
  title_llm?: boolean;     // 标题由小模型据正文生成（原始缺标题）
}

export interface NewsDigest {
  error?: string;
  available: boolean;
  range: [string, string];
  provider?: string;
  used_llm?: boolean;
  summary_model?: string;
  n_news?: number;
  n_days?: number;
  n_titled?: number;
  title_model?: string;
  themes?: NewsTheme[];
  timeline?: Array<{ date: string; count: number; sentiment: number }>;
  headlines?: NewsHeadline[];
  thinking?: string[];
  summary?: string;
  note?: string;
}

// ---- 数据新鲜度 / overlap（/api/runs/<id>/data_freshness）----
export type FreshLevel = 'good' | 'warn' | 'bad' | 'info';

export interface FreshCoverage {
  n_files: number;
  first: string | null;
  last: string | null;
}

export interface FreshCrawl {
  attempted: boolean;
  ok: boolean;
  fetched_range: [string, string] | null;
  days_fetched: number;
  deferred_days: number;
  files_before: number;
  files_after: number;
  items_fetched?: number | null;
  stdout_tail?: string;
  stderr_tail?: string;
  error?: string | null;
  elapsed_s?: number | null;
  skipped?: boolean;
  cancelled?: boolean;
  timeout?: boolean;
  reason?: string | null;
}

export interface FreshNews {
  source: string;
  dir: string | null;
  coverage_before: FreshCoverage;
  coverage_after: FreshCoverage;
  requested_days: number;
  have_days: number;
  missing_days: number;
  missing_days_after: number;
  missing_sample: string[];
  overlap_pct: number;
  crawl: FreshCrawl;
  verdict: string;
  verdict_level: FreshLevel;
}

export interface FreshMarketFetcher {
  kind: string;
  status: string;            // DATA_GAP | ok | partial | data_gap | disabled | unavailable | cancelled | no_universe
  would_fetch: number;
  note: string;
  fetched_dates?: string[];
  n_symbols?: number;
  requested_symbols?: number;
  symbol_errors?: number;
  unfetchable_days?: string[];
}

export interface FreshMarket {
  source: string;
  resolution: string;
  minute_dir: string;
  trading_days_in_range: number;
  minute_days_available: number;
  minute_days_missing: number;
  missing_sample: string[];
  coverage_pct: number | null;
  fetcher: FreshMarketFetcher;
  verdict: string;
  verdict_level: FreshLevel;
}

export interface DataFreshness {
  error?: string;
  generated: string;
  window: { start: string; end: string; effective_end: string; today: string };
  refresh_enabled: boolean;
  cap_days: number;
  news: FreshNews;
  market: FreshMarket;
  headline: string;
  level: FreshLevel;
}

// ---- 分钟线 K 线（/api/minute）----
export interface MinuteBar {
  minute: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  amount: number;
}

export interface MinuteResponse {
  symbol: string;
  date: string;
  bars: MinuteBar[];
  error?: string;
}

// ---- ReAct 量化研究 Agent ----
export interface ReactStep {
  i: number;
  action: string;
  agent: string;
  thought: string;
  observation: string;
  section: string;
}

export interface ReactFactorTest {
  factor: string;
  horizon_bars: number;
  horizon: string;
  ic: number | null;
  top_minus_bottom: number | null;
  n: number;
}

export interface ReactDataAudit {
  ok: boolean;
  fields?: string[];
  n_bars?: number;
  n_days?: number;
  bars_per_day?: number;
  date_range?: [string, string];
  session?: [string, string] | null;
  missing_rate?: number;
  volume_spike_bars?: number;
  extreme_volume_bars?: number;
  notes?: string[];
  note?: string;
}

export interface ReactStrategy {
  signal_factor?: string;
  factor_desc?: string;
  mechanism?: string;
  direction?: string;
  horizon_bars?: number;
  horizon?: string;
  entry?: string;
  side_rule?: string;
  hold?: string;
  stop?: string;
  filters?: string[];
  z_threshold?: number;
  error?: string;
}

export interface ReactFeeStress {
  fee: number;
  fee_bps: number;
  net_mean_return: number;
  tradable: boolean;
}

export interface ReactBacktest {
  n_trades: number;
  trades_per_day?: number;
  gross_mean_return?: number;
  win_rate?: number;
  max_drawdown?: number;
  cum_return?: number;
  top3_day_profit_share?: number;
  fee_stress?: ReactFeeStress[];
  daily_pnl?: Array<{ trade_date: string; pnl: number }>;
  standardization?: string;
  selection_caveat?: string;
  note?: string;
}

export interface ReactRisk {
  fee_sensitive?: boolean;
  flags?: string[];
}

export interface ReactReport {
  verdict: string;
  verdict_level: 'good' | 'warn' | 'bad';
  strengths: string[];
  risks: string[];
  next_steps: string[];
  critique?: Critique;
}

export interface ReactCrossStock {
  symbol: string;
  ic: number | null;
  n_trades: number;
  win_rate: number | null;
  gross_mean_return: number | null;
  fee3_tradable: boolean | null;
}

export interface ReactCrossSection {
  available: boolean;
  note?: string;
  factor?: string;
  horizon?: string;
  n_stocks?: number;
  mean_ic?: number;
  median_ic?: number;
  ic_dispersion?: number;
  pct_same_sign?: number;
  pct_fee_tradable?: number;
  mean_win_rate?: number | null;
  robust?: boolean;
  stocks?: ReactCrossStock[];
}

export interface ReactSections {
  data_audit?: ReactDataAudit;
  factors?: { factors: Array<{ name: string; desc: string; mechanism: string }> };
  factor_tests?: { tests: ReactFactorTest[]; best: ReactFactorTest | null };
  strategy?: ReactStrategy;
  backtest?: ReactBacktest;
  risk?: ReactRisk;
  cross_section?: ReactCrossSection;
  factor_combo?: FactorCombo;
  report?: ReactReport;
}

export interface ReactRun {
  error?: string;
  kind: string;
  run_id: string;
  created: string;
  symbol: string;
  task: string;
  range: [string, string];
  resolution: string;
  provider: string;
  used_llm: boolean;
  model?: string;
  steps: ReactStep[];
  sections: ReactSections;
  report: ReactReport;
  best_factor?: ReactFactorTest | null;
  interventions?: string[];
  caveat?: string;
}

// Round 4：Alpha/Beta 归因 + 衰减/regime/拥挤诊断
export interface AlphaBetaAttribution {
  segment: string;
  available: boolean;
  reason?: string;
  detail?: string;
  n_days?: number;
  net_beta?: number;
  net_beta_t_nw?: number | null;
  net_beta_minus1_t_nw?: number | null;
  residual_alpha_net?: number;
  residual_alpha_t_nw?: number | null;
  beta_explained_var_ratio?: number | null;
  residual_alpha_significant?: boolean;
  beta_dominates_variance?: boolean;
  leverage_like?: boolean;
  pseudo_alpha_suspected?: boolean;
  verdict?: string;
  level?: string;
  nw_lag?: number;
  caveat?: string;
}

export interface AlphaBetaICCollapse {
  available: boolean;
  reason?: string;
  ic_style_neutralized?: number | null;
  ic_style_plus_beta_neutralized?: number | null;
  collapse_ratio?: number | null;
  beta_meta?: { attached?: boolean; imputed_ratio?: number; merge_hit_ratio?: number; index_code?: string };
  note?: string;
}

export interface AlphaBetaDecay {
  n_folds: number;
  oos_ic_series: number[];
  oos_sign_consistency?: number | null;
  direction?: string | null;
  last_over_first_ic?: number | null;
  decay_suspected?: boolean | null;
  reason?: string;
  detail?: string;
  note?: string;
}

export interface RegimeFragilityOne {
  fragile_flag?: boolean | null;
  reason?: string;
  sign_flips?: boolean;
  worst_regime?: string;
  worst_regime_ic?: number;
  regime_ic?: Record<string, number>;
  valid_regimes?: string[];
  insufficient_regimes?: string[];
  detail?: string;
  note?: string;
}

export interface AlphaBetaCrowding {
  factor: string;
  mean_turnover?: number | null;
  eff_holdings?: number | null;
  peers?: string[];
  independent_residual_ic?: number | null;
  increment?: number | null;
  covered_by_classic?: boolean;
  crowded_flag?: boolean;
  detail?: string;
  note?: string;
}

export interface AlphaBetaStatNeutralization {
  available: boolean;
  reason?: string;
  n_pc?: number;
  ic_full_neutralized?: number | null;
  ic_style_plus_beta_neutralized?: number | null;
  pca_collapse_ratio?: number | null;
  eff_stocks_median?: number | null;
  dof_min?: number;
  skipped_section_ratio?: number;
  reliable?: boolean;
  imputed_ratio?: number | null;
  mp_signal_last?: number | null;
  q_last?: number | null;
  note?: string;
}

export interface CapacityPoint {
  aum: number;
  net_mean: number | null;
  net_sharpe: number | null;
  avg_participation: number | null;
  cap_hit_ratio: number | null;
}

export interface AlphaBetaCapacity {
  available: boolean;
  reason?: string;
  n_days?: number;
  impact_coefs?: number[];
  aum_grid?: number[];
  max_participation?: number;
  baseline_sharpe?: number | null;
  curves?: { impact_coef: number; points: CapacityPoint[] }[];
  capacity_limits?: { impact_coef: number; capacity_aum_half_sharpe: number | null; censored?: boolean; baseline_sharpe?: number | null }[];
  capacity_aum_range?: [number, number] | null;
  capacity_range_censored?: boolean;
  capacity_undefined_reason?: string | null;
  grid_max?: number;
  adv_vol_missing_ratio?: number | null;
  note?: string;
}

export interface CostSensitivity {
  available: boolean;
  reason?: string;
  n_days?: number;
  gross_mean?: number | null;
  mean_carry?: number;
  curve?: { roundtrip_bps: number; net_mean: number | null; net_sharpe: number | null }[];
  breakeven_roundtrip_bps?: number | null;
  note?: string;
}

export interface SubintervalStability {
  available: boolean;
  reason?: string;
  detail?: string;
  n_research_days?: number;
  segments?: { lo: string; hi: string; n_days: number; ic: number | null; insufficient?: boolean }[];
  n_valid_segments?: number;
  sign_consistency?: number | null;
  sign_consistency_reason?: string | null;
  weakest_segment_ic?: number;
  mean_ic?: number;
  note?: string;
}

export interface SamplingRobustness {
  available?: boolean;
  block_bootstrap?: {
    available: boolean; reason?: string; n_points?: number; block_len?: number; seed?: number;
    ic_point?: number; ic_mean?: number; ic_std?: number; same_sign_ratio?: number; pct_5?: number; pct_95?: number; note?: string;
  };
  jackknife_dropname?: {
    available: boolean; reason?: string; ic_mean?: number; ic_std?: number; same_sign_ratio?: number; n_symbols?: number; note?: string;
  };
  note?: string;
}

export interface ParamNeighborhood {
  available: boolean;
  reason?: string;
  family?: string;
  members?: { factor_id: string; lookback: number; ic: number | null }[];
  same_sign_across_windows?: boolean | null;
  degenerate?: boolean;
  note?: string;
}

export interface ScorecardDim {
  dimension: string;
  color: 'green' | 'yellow' | 'red' | 'gray';
  value: number | null;
  rule: string;
  caveat?: string;
  is_assumption: boolean;
  pit_safe: boolean;
}

export interface Scorecard {
  error?: string;
  factor: string;
  dimensions: ScorecardDim[];
  gated_fdr_nw: boolean;
  overall_color: 'green' | 'yellow' | 'red' | 'gray';
  red_core_dimensions: string[];
  assumption_red_dimensions: string[];
  soft_objections: { check: string; detail: string }[];
  roundtrip_bps: number;
  aggregation_rule: string;
  disclaimer: string;
}

export interface AlphaBeta {
  error?: string;
  factor: string;
  portfolio_attribution: AlphaBetaAttribution;
  ic_collapse: AlphaBetaICCollapse;
  statistical_neutralization?: AlphaBetaStatNeutralization;
  capacity?: AlphaBetaCapacity;
  cost_sensitivity?: CostSensitivity;
  subinterval_stability?: SubintervalStability;
  sampling_robustness?: SamplingRobustness;
  param_neighborhood?: ParamNeighborhood;
  decay: AlphaBetaDecay;
  regime_fragility: { vol_regime: RegimeFragilityOne; trend_regime: RegimeFragilityOne };
  crowding: AlphaBetaCrowding;
  critic?: { survives: boolean; objections: { check: string; severity: string; detail: string }[]; verdict?: string };
  verdict: string;
  level: string;
  headline: string;
  note?: string;
}

// Round 7：候选对比与决策层
export interface CandidateCard {
  label: string;
  kind: 'single' | 'combo';
  gate_kind: string;
  gated_fdr_nw: boolean | null;
  overall_color: 'green' | 'yellow' | 'red' | 'gray';
  dimensions: ScorecardDim[];
  core_green_count: number;
  same_sign_consistency: number | null;
  net_sharpe: number | null;
  net_beta: number | null;
  dir_norm_ic: number | null;
  mean_turnover: number | null;
  rank: number;
  sort_key: { core_green_count: number; same_sign_consistency: number | null; net_sharpe: number | null; net_sharpe_note: string };
  combo_sig_level?: string | null;
  combo_caveat?: string;
}

export interface CandidateComparison {
  error?: string;
  available?: boolean;
  reason?: string;
  caliber?: { buy_time: string; sell_time: string; top_quantile: number; scheme: string; roundtrip_bps: number; sell_postpone: boolean; note?: string };
  single_layer: CandidateCard[];
  combo_layer: CandidateCard[];
  sealed_review: { label: string; sealed_ic: number }[];
  truncated?: { gated_total: number; gated_shown: number; pareto_total: number; combo_shown: number };
  ranking_rule: string;
  disclaimer: string;
}

// Round 8：可审计尽调报告
export interface DossierReport {
  error?: string;
  run_id: string;
  created?: string;
  title: string;
  sections: {
    summary?: {
      factor_under_review?: string | null;
      headline_authority?: string;
      fdr_nw_gated?: boolean;
      n_gated_factors?: number;
      auxiliary_scorecard_overall_color?: string | null;
      auxiliary_scorecard_note?: string;
      auxiliary_sealed_note?: string;
      evidence_hierarchy?: string;
      disclaimer?: string;
    };
    reproducibility?: {
      caliber_version?: string; seed?: number; resolution?: string; range?: [string, string];
      data_coverage?: Record<string, number | null>; roundtrip_bps?: number | null; cost_caliber_note?: string;
    };
    honest_limits?: {
      system_level_data_gaps?: string[];
      local_caveats?: { text: string; source: string }[];
      stage_errors?: { artifact: string; error: string }[];
      completeness_note?: string;
    };
    [k: string]: unknown;
  };
  sources: { artifact: string; json_path: string }[];
  data_gaps: string[];
  stage_errors: { artifact: string; error: string }[];
  disclaimer: string;
  markdown: string;
}

// ---- Advisor 交叉评审（Round 11）----
export type AdvisorVerdict = 'pass' | 'watch' | 'fail';
export type AdvisorSeverity = 'high' | 'medium' | 'low';

export interface AdvisorFinding {
  severity: AdvisorSeverity;
  title: string;
  detail: string;
  evidence: string;
  action: string;
}

export interface AdvisorBlock {
  id: string;
  name: string;
  role: string;
  score: number;
  verdict: AdvisorVerdict;
  summary: string;
  findings: AdvisorFinding[];
}

export interface AdvisorChecklistItem {
  item: string;
  status: AdvisorVerdict;
  evidence: string;
}

export interface AdvisorProcessAudit {
  status: AdvisorVerdict;
  summary: string;
  totals: Record<string, number | string | null>;
  thresholds: Record<string, number | null>;
}

export interface AdvisorReview {
  generated_at: string;
  method: string;
  overall: {
    verdict: AdvisorVerdict;
    score: number;
    summary: string;
    blocking_issues: AdvisorFinding[];
  };
  advisors: AdvisorBlock[];
  checklist: AdvisorChecklistItem[];
  next_actions: string[];
  evidence_refs: string[];
  process_audit?: AdvisorProcessAudit;
  caveat: string;
  error?: string;
}
