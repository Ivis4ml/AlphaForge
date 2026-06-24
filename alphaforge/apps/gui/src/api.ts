import type {
  RunSummary, Manifest, DataQuality, Factors, SingleFactor,
  GovernanceResult, AgentSearch, Exp1, Exp2, Exp3, Exp4, Ablation,
  Discovery, MarketState, Job, ApiConfig,
  EventsResponse, TradeTape, Significance, NewsDigest, MinuteResponse, ReactRun, Portfolio, ToolkitInfo, FactorCombo, FactorExport, AlphaBeta, Scorecard, CandidateComparison, DossierReport, AdvisorReview, DataFreshness
} from './types';

const BASE = '/api';

// ---- ApiResult 错误包络（Round 14）：区分"加载失败/不存在(404)"与"空数据"，供三态重试用 ----
export interface ApiErrorBody { error?: string; detail?: string; status_code?: number; [k: string]: unknown }
export interface ApiResult<T> { data: T | null; error: ApiErrorBody | null; status_code: number }
export interface FetchOptions { cacheMs?: number; timeoutMs?: number; force?: boolean }

const _apiCache = new Map<string, { ts: number; res: ApiResult<unknown> }>();

async function fetchJSONResult<T>(url: string, opts: FetchOptions = {}): Promise<ApiResult<T>> {
  const { cacheMs = 0, timeoutMs = 0, force = false } = opts;
  if (!force && cacheMs > 0) {
    const c = _apiCache.get(url);
    if (c && Date.now() - c.ts < cacheMs) return c.res as ApiResult<T>;
  }
  let ctrl: AbortController | undefined;
  let to: number | undefined;
  try {
    if (timeoutMs > 0 && typeof AbortController !== 'undefined') {
      ctrl = new AbortController();
      to = window.setTimeout(() => ctrl!.abort(), timeoutMs);
    }
    const res = await fetch(url, ctrl ? { signal: ctrl.signal } : undefined);
    if (to) window.clearTimeout(to);
    if (!res.ok) {
      let body: ApiErrorBody | null = null;
      try { body = await res.json(); } catch { /* 非 JSON 错误体 */ }
      return { data: null, error: (body && body.error) ? body : { error: `HTTP ${res.status}`, status_code: res.status }, status_code: res.status };
    }
    const data = await res.json();
    // 200 一律视为【传输成功】：业务软错误(body.error，如 _safe 写入的 {error,trace})交给各组件自行降级
    // (组件普遍用 d && !d.error 判定并显示 Empty/caveat)。探测层只据 HTTP 状态码分三态，避免把"可渲染/可降级的
    // 产物"误拦成加载失败（复审 major）。这样 fetchJSON 对 200 也原样返回 body，与 R14 前行为一致。
    const out: ApiResult<T> = { data: data as T, error: null, status_code: res.status };
    if (cacheMs > 0) _apiCache.set(url, { ts: Date.now(), res: out });
    return out;
  } catch (e) {
    if (to) window.clearTimeout(to);
    return { data: null, error: { error: String(e) }, status_code: 0 };   // 网络/超时/中止
  }
}

// 保留旧签名（7+ 调用方依赖 T|null）：内部走 fetchJSONResult，不缓存（含 getEvents 轮询，必须每次取新）。
async function fetchJSON<T>(url: string): Promise<T | null> {
  const r = await fetchJSONResult<T>(url);
  return r.error ? null : r.data;
}

// 通用产物拉取（带 8s 缓存 + 30s 超时）：供 ArtifactStage 三态探测；区分 404(missing)/HTTP 错误(error)/200(ready)。
// 注：各 artifact 组件自取走 fetchJSON(不缓存)，与本探测各取一次（双取一次，体量小可接受），并非共享同一请求。
export async function getArtifactResult<T = unknown>(runId: string, name: string, opts: FetchOptions = {}): Promise<ApiResult<T>> {
  return fetchJSONResult<T>(`${BASE}/runs/${runId}/${name}`, { cacheMs: 8000, timeoutMs: 30000, ...opts });
}

export function apiErrorMessage(err: ApiErrorBody | null | undefined, fallback = '加载失败，请确认后端是否运行后重试。'): string {
  return (err && (err.detail || err.error)) || fallback;
}

export async function getRuns(): Promise<RunSummary[]> {
  return (await fetchJSON<RunSummary[]>(`${BASE}/runs`)) ?? [];
}

export async function getManifest(runId: string): Promise<Manifest | null> {
  return fetchJSON<Manifest>(`${BASE}/runs/${runId}/manifest`);
}

export async function getDataQuality(runId: string): Promise<DataQuality | null> {
  return fetchJSON<DataQuality>(`${BASE}/runs/${runId}/data_quality`);
}

export async function getFactors(runId: string): Promise<Factors | null> {
  return fetchJSON<Factors>(`${BASE}/runs/${runId}/factors`);
}

export async function getSingleFactor(runId: string): Promise<SingleFactor | null> {
  return fetchJSON<SingleFactor>(`${BASE}/runs/${runId}/single_factor`);
}

export async function getGovernance(runId: string): Promise<GovernanceResult | null> {
  return fetchJSON<GovernanceResult>(`${BASE}/runs/${runId}/governance`);
}

export async function getAgentSearch(runId: string): Promise<AgentSearch | null> {
  return fetchJSON<AgentSearch>(`${BASE}/runs/${runId}/agent_search`);
}

export async function getExp1(runId: string): Promise<Exp1 | null> {
  return fetchJSON<Exp1>(`${BASE}/runs/${runId}/experiments/exp1`);
}

export async function getExp2(runId: string): Promise<Exp2 | null> {
  return fetchJSON<Exp2>(`${BASE}/runs/${runId}/experiments/exp2`);
}

export async function getExp3(runId: string): Promise<Exp3 | null> {
  return fetchJSON<Exp3>(`${BASE}/runs/${runId}/experiments/exp3`);
}

export async function getExp4(runId: string): Promise<Exp4 | null> {
  return fetchJSON<Exp4>(`${BASE}/runs/${runId}/experiments/exp4`);
}

export async function getAblation(runId: string): Promise<Ablation | null> {
  return fetchJSON<Ablation>(`${BASE}/runs/${runId}/experiments/ablation`);
}

export async function getDiscovery(runId: string): Promise<Discovery | null> {
  return fetchJSON<Discovery>(`${BASE}/runs/${runId}/discovery`);
}

export async function getMarketState(runId: string): Promise<MarketState | null> {
  return fetchJSON<MarketState>(`${BASE}/runs/${runId}/market_state`);
}

export async function getEvents(runId: string, since = 0): Promise<EventsResponse | null> {
  return fetchJSON<EventsResponse>(`${BASE}/runs/${runId}/events?since=${since}`);
}

export async function getTradeTape(runId: string): Promise<TradeTape | null> {
  return fetchJSON<TradeTape>(`${BASE}/runs/${runId}/trade_tape`);
}

export async function getSignificance(runId: string): Promise<Significance | null> {
  return fetchJSON<Significance>(`${BASE}/runs/${runId}/significance`);
}

export async function getPortfolio(runId: string): Promise<Portfolio | null> {
  return fetchJSON<Portfolio>(`${BASE}/runs/${runId}/portfolio`);
}

export async function getAlphaBeta(runId: string): Promise<AlphaBeta | null> {
  return fetchJSON<AlphaBeta>(`${BASE}/runs/${runId}/alpha_beta`);
}

export async function getScorecard(runId: string): Promise<Scorecard | null> {
  return fetchJSON<Scorecard>(`${BASE}/runs/${runId}/scorecard`);
}

export async function getCandidateComparison(runId: string): Promise<CandidateComparison | null> {
  return fetchJSON<CandidateComparison>(`${BASE}/runs/${runId}/candidate_comparison`);
}

export async function getDossierReport(runId: string): Promise<DossierReport | null> {
  return fetchJSON<DossierReport>(`${BASE}/runs/${runId}/dossier_report`);
}

export async function getToolkit(): Promise<ToolkitInfo | null> {
  return fetchJSON<ToolkitInfo>(`${BASE}/toolkit`);
}

export async function getFactorCombo(runId: string): Promise<FactorCombo | null> {
  return fetchJSON<FactorCombo>(`${BASE}/runs/${runId}/factor_combo`);
}

export async function getFactorExport(runId: string): Promise<FactorExport | null> {
  return fetchJSON<FactorExport>(`${BASE}/runs/${runId}/factor_export`);
}

export async function getAdvisorReview(runId: string): Promise<AdvisorReview | null> {
  return fetchJSON<AdvisorReview>(`${BASE}/runs/${runId}/advisor_review`);
}

export async function deepenAdvisor(runId: string): Promise<{ source: string; narrative: string } | null> {
  try {
    const res = await fetch(`${BASE}/advisor-deepen`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ run_id: runId }),
    });
    if (!res.ok) return null;
    return res.json();
  } catch {
    return null;
  }
}

export async function explain(
  question: string, context: string, opts?: { runId?: string; view?: string },
): Promise<{ answer: string; source: string } | null> {
  try {
    const res = await fetch(`${BASE}/explain`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, context, run_id: opts?.runId, view: opts?.view }),
    });
    if (!res.ok) return null;
    return res.json();
  } catch {
    return null;
  }
}

export async function getNewsDigest(runId: string): Promise<NewsDigest | null> {
  return fetchJSON<NewsDigest>(`${BASE}/runs/${runId}/news_digest`);
}

export async function getDataFreshness(runId: string): Promise<DataFreshness | null> {
  return fetchJSON<DataFreshness>(`${BASE}/runs/${runId}/data_freshness`);
}

export async function getMinute(symbol: string, date: string): Promise<MinuteResponse | null> {
  return fetchJSON<MinuteResponse>(`${BASE}/minute?symbol=${encodeURIComponent(symbol)}&date=${encodeURIComponent(date)}`);
}

export async function getReactRun(runId: string): Promise<ReactRun | null> {
  return fetchJSON<ReactRun>(`${BASE}/runs/${runId}/react_run`);
}

export async function createReactRun(params: {
  symbol: string; task: string; start: string; end: string; use_llm?: boolean; model?: string;
}): Promise<{ job_id: string; status: string } | null> {
  try {
    const res = await fetch(`${BASE}/agent-react`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(params),
    });
    if (!res.ok) return null;
    return res.json();
  } catch {
    return null;
  }
}

export async function getConfig(): Promise<ApiConfig | null> {
  return fetchJSON<ApiConfig>(`${BASE}/config`);
}

export async function createRun(params: {
  start: string;
  end: string;
  max_factors?: number;
  with_experiments?: boolean;
  use_llm?: boolean;
  search_mode?: string;
  reward_mode?: string;
  fdr_alpha?: number;
  model?: string;
  n_lenses?: number;
  per_lens?: number;
  combo_max_rounds?: number;
  mcts_c_puct?: number;
  mcts_max_combo?: number;
  refresh_crawl?: boolean;
  crawl_cap_days?: number;
}): Promise<{ job_id: string; status: string } | null> {
  try {
    const res = await fetch(`${BASE}/run`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(params),
    });
    if (!res.ok) return null;
    return res.json();
  } catch {
    return null;
  }
}

export async function continueReactRun(params: {
  run_id: string; instruction: string; use_llm?: boolean; model?: string;
}): Promise<{ run_id: string; status: string } | null> {
  try {
    const res = await fetch(`${BASE}/agent-react/continue`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(params),
    });
    if (!res.ok) return null;
    return res.json();
  } catch {
    return null;
  }
}

export async function getJobs(): Promise<Job[]> {
  return (await fetchJSON<Job[]>(`${BASE}/jobs`)) ?? [];
}

export async function cancelJob(runId: string): Promise<boolean> {
  try {
    const res = await fetch(`${BASE}/jobs/cancel`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ run_id: runId }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

export async function deleteJob(runId: string): Promise<boolean> {
  try {
    const res = await fetch(`${BASE}/jobs/${encodeURIComponent(runId)}`, { method: 'DELETE' });
    return res.ok;
  } catch {
    return false;
  }
}
