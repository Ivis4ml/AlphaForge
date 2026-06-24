// Artifact 舞台：把时间线里出现的 artifact 映射成可交互组件；非核心产物给"深入分析"入口。
import React, { useCallback, useEffect, useState } from 'react';
import { NavLink } from 'react-router-dom';
import { getArtifactResult, apiErrorMessage } from '../api';
import LoadingSpinner from './LoadingSpinner';
import ErrorBoundary from './ErrorBoundary';
import TradeAnimation from '../views/artifacts/TradeAnimation';
import ABTest from '../views/artifacts/ABTest';
import Significance from '../views/artifacts/Significance';
import Portfolio from '../views/artifacts/Portfolio';
import AlphaBeta from '../views/artifacts/AlphaBeta';
import Scorecard from '../views/artifacts/Scorecard';
import CandidateComparison from '../views/artifacts/CandidateComparison';
import DossierReport from '../views/artifacts/DossierReport';
import FactorCombo from '../views/artifacts/FactorCombo';
import FactorExport from '../views/artifacts/FactorExport';
import FactorCard from '../views/artifacts/FactorCard';
import NewsThinking from '../views/artifacts/NewsThinking';
import DataFreshness from '../views/artifacts/DataFreshness';
import AdvisorReview from '../views/artifacts/AdvisorReview';
import { MiniStat, Badge } from './ui';
import { color, fmt } from '../theme';

export type ArtRef = { type: string; ref: string; title: string };

const COMP: Record<string, React.FC<{ runId: string }>> = {
  trade_tape: TradeAnimation,
  portfolio: Portfolio,
  alpha_beta: AlphaBeta,
  scorecard: Scorecard,
  candidate_comparison: CandidateComparison,
  dossier_report: DossierReport,
  factor_combo: FactorCombo,
  factor_export: FactorExport,
  advisor_review: AdvisorReview,
  significance: Significance,
  news_digest: NewsThinking,
  data_freshness: DataFreshness,
  discovery: FactorCard,
  'experiments/exp1': ABTest,
};

const LABEL: Record<string, string> = {
  trade_tape: '交易动画',
  portfolio: '组合构建',
  alpha_beta: 'Alpha/Beta 归因',
  scorecard: '可投资性评分卡',
  candidate_comparison: '候选对比',
  dossier_report: '尽调报告',
  factor_combo: 'GRPO 组合搜索',
  factor_export: '因子产出',
  advisor_review: 'Advisor 交叉评审',
  significance: '回归显著性',
  news_digest: '舆情上下文',
  data_freshness: '数据新鲜度',
  discovery: '因子卡',
  experiments: 'AB 回测',
  single_factor: '单因子',
  data_quality: '数据质量',
  factors: '因子库',
  governance: '治理门控',
  market_state: '市场状态',
  agent_search: '搜寻结果',
};

const DEEP: Record<string, { label: string; route: string }> = {
  single_factor: { label: '单因子回测', route: '/backtest' },
  data_quality: { label: '数据质量', route: '/data-quality' },
  factors: { label: '因子库', route: '/factors' },
  governance: { label: '治理门控', route: '/governance' },
  market_state: { label: '市场状态时间线', route: '/backtest' },
  agent_search: { label: '搜寻 Agent 结果', route: '/agent' },
};

/* eslint-disable @typescript-eslint/no-explicit-any */
// 链接型产物的内联摘要（用户反馈：不要只给超链接，先给关键总结，链接过去看完整细节）。
function deepSummary(refKey: string, data: any): React.ReactNode {
  if (!data) return null;
  switch (refKey) {
    case 'single_factor': {
      const r = (data.ranking || []) as Array<{ factor_id: string; rank_ic?: number; icir?: number }>;
      if (!r.length) return null;
      const top = r[0];
      return (
        <>
          <div className="grid grid-3" style={{ marginBottom: 12 }}>
            <MiniStat label="评估因子数" value={r.length} />
            <MiniStat label={`最优 ${top.factor_id}`} value={`RankIC ${fmt(top.rank_ic, 4)}`} tone={(top.rank_ic ?? 0) >= 0 ? 'good' : 'bad'} />
            <MiniStat label="最优 ICIR" value={fmt(top.icir, 2)} />
          </div>
          <div style={{ fontSize: 12, color: color.textMuted }}>前三：{r.slice(0, 3).map((x) => `${x.factor_id}(${fmt(x.rank_ic, 3)})`).join('、')}</div>
        </>
      );
    }
    case 'governance': {
      const nl = data.no_lookahead?.all_pass;
      const fdr = data.fdr;
      const oos = data.oos_walk_forward;
      return (
        <>
          <div className="grid grid-3" style={{ marginBottom: 12 }}>
            <MiniStat label="无未来函数" value={nl ? '通过' : '未通过'} tone={nl ? 'good' : 'bad'} />
            <MiniStat label={`FDR 显著(α=${fdr?.threshold ?? '—'})`} value={fdr ? `${fdr.n_significant}/${fdr.n}` : '—'} tone={(fdr?.n_significant ?? 0) > 0 ? 'good' : 'default'} />
            <MiniStat label="全局试验数" value={data.n_trials_global ?? '—'} />
          </div>
          {oos && <div style={{ fontSize: 12, color: color.textMuted }}>样本外 walk-forward：IC 均值 {fmt(oos.oos_ic_mean, 4)} · {oos.n_folds} 折{oos.oos_sign_consistency != null ? ` · 符号一致 ${Math.round(oos.oos_sign_consistency * 100)}%` : ''}</div>}
        </>
      );
    }
    case 'factors': {
      const meta = (data.metadata || []) as Array<{ category?: string }>;
      const cats: Record<string, number> = {};
      meta.forEach((m) => { const c = m.category || '其他'; cats[c] = (cats[c] || 0) + 1; });
      return (
        <>
          <div className="grid grid-3" style={{ marginBottom: 12 }}>
            <MiniStat label="因子总数" value={data.n_factors ?? meta.length} />
            <MiniStat label="类别数" value={Object.keys(cats).length} />
          </div>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {Object.entries(cats).slice(0, 8).map(([c, num]) => <Badge key={c} tone="neutral">{c} {num}</Badge>)}
          </div>
        </>
      );
    }
    case 'data_quality':
      return (
        <div className="grid grid-3">
          <MiniStat label="质量自检" value={data.ok ? '通过' : '有问题'} tone={data.ok ? 'good' : 'bad'} />
          <MiniStat label="股票×交易日" value={`${data.n_symbols ?? '—'}×${data.n_days ?? '—'}`} />
          <MiniStat label="缺失分钟日" value={data.minute_days_missing ?? 0} tone={(data.minute_days_missing ?? 0) > 0 ? 'bad' : 'good'} />
        </div>
      );
    case 'market_state': {
      const ds = (data.daily_state || []) as unknown[];
      const rc = data.regime_conditioned_ic;
      return (
        <>
          <div className="grid grid-3" style={{ marginBottom: rc ? 12 : 0 }}>
            <MiniStat label="状态时间线" value={`${ds.length} 日`} />
            {rc?.factor && <MiniStat label="条件 IC 因子" value={rc.factor} />}
          </div>
          {rc && <div style={{ fontSize: 12, color: color.textMuted }}>分波动/趋势 regime 的条件 RankIC（详见完整视图）</div>}
        </>
      );
    }
    case 'agent_search': {
      const best = data.best_new_factor;
      const mc = data.marginal_contribution;
      return (
        <div className="grid grid-3">
          <MiniStat label="发现因子数" value={data.n_discovered ?? (data.rounds?.length ?? 0)} />
          {best && <MiniStat label="最佳新因子" value={best.factor_id ?? '—'} />}
          {mc && <MiniStat label="残差增量 IC" value={fmt(mc.increment ?? mc.residual_rank_ic, 4)} />}
        </div>
      );
    }
    default:
      return null;
  }
}

// 链接型产物：内联关键摘要(3 态 + 重试) + 跳完整专属视图的链接。
const DeepArtifact: React.FC<{ runId: string; refKey: string }> = ({ runId, refKey }) => {
  const d = DEEP[refKey] ?? { label: LABEL[refKey] ?? refKey, route: '/' };
  const [token, setToken] = useState(0);
  const { state, msg, data } = useArtifact<any>(runId, refKey, token);
  const summary = state === 'ready' ? deepSummary(refKey, data) : null;
  return (
    <div className="card card-pad">
      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 10, marginBottom: 12, flexWrap: 'wrap' }}>
        <div style={{ fontWeight: 600, fontSize: 15 }}>{d.label}</div>
        <NavLink to={d.route} className="btn-ghost" style={{ textDecoration: 'none' }}>查看完整 {d.label} →</NavLink>
      </div>
      {state === 'loading' && <div className="empty">加载摘要…</div>}
      {state === 'missing' && <div style={{ fontSize: 13, color: color.textMuted }}>该产物尚未生成（运行可能未完成）。</div>}
      {state === 'error' && <div style={{ fontSize: 13, color: color.bad }}>{msg} <button className="btn-ghost" onClick={() => setToken((t) => t + 1)}>重试</button></div>}
      {state === 'ready' && (summary || <div style={{ fontSize: 13, color: color.textMuted }}>点击右上角在「深入分析」查看完整交互细节。</div>)}
    </div>
  );
};
/* eslint-enable @typescript-eslint/no-explicit-any */

// factor_combo 标签按搜索模式动态化（修复"恒为 GRPO 组合搜索"）；both 以对比子项同时存在为判据
// （后端 both run 的 config.search_mode 写胜者模式而非 'both'）；取不到 combo（旧 run）回退静态。
type ComboMeta = { config?: { search_mode?: string }; comparison?: { winner?: string; grpo?: unknown; grpo_mcts?: unknown } } | null;
function comboLabel(combo?: ComboMeta): string {
  if (combo?.comparison?.grpo && combo?.comparison?.grpo_mcts) return 'GRPO×MCTS 对比';
  const sm = combo?.config?.search_mode;
  if (sm === 'grpo_mcts') return 'MCTS 树搜索';
  if (sm === 'grpo') return 'GRPO 组合搜索';
  return LABEL.factor_combo;
}

// 产物加载三态（Round 14）：探测 /api/runs/<id>/<name>（带缓存，与组件自取共享）→ 区分 加载中 / 不存在(404) / 失败 / 就绪。
type LoadState = 'loading' | 'missing' | 'error' | 'ready';
function useArtifact<T = unknown>(runId: string, name: string, token: number): { state: LoadState; msg: string; data: T | null } {
  const [state, setState] = useState<LoadState>('loading');
  const [msg, setMsg] = useState('');
  const [data, setData] = useState<T | null>(null);
  useEffect(() => {
    let alive = true;
    setState('loading'); setMsg('');
    getArtifactResult<T>(runId, name, { force: token > 0 }).then((r) => {
      if (!alive) return;
      if (r.error) {
        setState(r.status_code === 404 ? 'missing' : 'error');
        setMsg(apiErrorMessage(r.error));
      } else {
        setData(r.data);
        setState('ready');
      }
    });
    return () => { alive = false; };
  }, [runId, name, token]);
  return { state, msg, data };
}

const ArtifactNotice: React.FC<{ kind: 'missing' | 'error'; msg: string; onRetry: () => void }> = ({ kind, msg, onRetry }) => (
  <div className="card card-pad" style={{ borderLeft: `3px solid ${kind === 'error' ? color.bad : color.warn}` }}>
    <div style={{ fontWeight: 600, color: kind === 'error' ? color.bad : color.warn, marginBottom: 6 }}>
      {kind === 'error' ? '产物加载失败' : '产物尚未生成'}
    </div>
    <div style={{ fontSize: 13, color: color.textMuted, marginBottom: 14, lineHeight: 1.6 }}>
      {kind === 'error' ? msg : '该产物可能仍在生成（运行未完成），或本次运行未产出。'}
    </div>
    <button className="btn-ghost" onClick={onRetry}>重试</button>
  </div>
);

// 把活动产物组件包进：三态探测 + 渲染崩溃边界（key=重试令牌使重试时重挂、清缓存重取）。
const ArtifactHost: React.FC<{ runId: string; name: string; Comp: React.FC<{ runId: string }> }> = ({ runId, name, Comp }) => {
  const [token, setToken] = useState(0);
  const retry = useCallback(() => setToken((t) => t + 1), []);
  const { state, msg } = useArtifact(runId, name, token);
  if (state === 'loading') return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (state === 'missing') return <ArtifactNotice kind="missing" msg={msg} onRetry={retry} />;
  if (state === 'error') return <ArtifactNotice kind="error" msg={msg} onRetry={retry} />;
  return (
    <ErrorBoundary key={token} fallback={<ArtifactNotice kind="error" msg="视图渲染出错。" onRetry={retry} />}>
      <Comp runId={runId} />
    </ErrorBoundary>
  );
};

const ArtifactStage: React.FC<{ runId: string; artifacts: ArtRef[]; active: string; onSelect: (ref: string) => void; combo?: ComboMeta }> = ({
  runId, artifacts, active, onSelect, combo,
}) => {
  if (artifacts.length === 0) {
    return <div className="card card-pad"><div className="empty">artifact 将随时间线推进逐步生成…</div></div>;
  }
  const activeArt = artifacts.find((a) => a.ref === active) ?? artifacts[0];
  const Comp = COMP[activeArt.ref];
  return (
    <div>
      <div className="stage-head">
        <div style={{ fontWeight: 700, fontSize: 15, letterSpacing: '-0.015em' }}>成果 · Artifacts</div>
        <div className="stage-chips">
          {artifacts.map((a) => (
            <button
              key={a.ref}
              className={`stage-chip ${a.ref === activeArt.ref ? 'active' : ''}`}
              onClick={() => onSelect(a.ref)}
            >
              {(a.ref === 'factor_combo' || a.type === 'factor_combo') ? comboLabel(combo) : (LABEL[a.type] ?? LABEL[a.ref] ?? a.title)}
            </button>
          ))}
        </div>
      </div>
      <div key={activeArt.ref}>
        {Comp ? <ArtifactHost runId={runId} name={activeArt.ref} Comp={Comp} /> : <DeepArtifact runId={runId} refKey={activeArt.ref} />}
      </div>
    </div>
  );
};

export default ArtifactStage;
