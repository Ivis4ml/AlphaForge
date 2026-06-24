import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  getRuns, getManifest, getDataQuality, getSingleFactor, createRun,
  getJobs, getEvents, cancelJob, deleteJob,
} from '../api';
import type { RunSummary, Manifest, DataQuality, SingleFactor, Job } from '../types';
import LoadingSpinner from '../components/LoadingSpinner';
import { Callout, Stat, Card, Badge, Empty, ViewHeader } from '../components/ui';
import { color, fmt } from '../theme';
import { PHASE_ORDER, kindLabel, STATUS_META } from '../constants';

interface DashboardProps {
  runId: string;
  onRunChange: (id: string) => void;
}

const ACTIVE = new Set(['running', 'queued']);

const Dashboard: React.FC<DashboardProps> = ({ runId, onRunChange }) => {
  const navigate = useNavigate();
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [progress, setProgress] = useState<Record<string, number>>({});   // run_id -> phase 百分比
  const [manifest, setManifest] = useState<Manifest | null>(null);
  const [dq, setDq] = useState<DataQuality | null>(null);
  const [sf, setSf] = useState<SingleFactor | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<Record<string, string>>({});           // run_id -> 乐观状态(cancelling/deleting)

  const [formStart, setFormStart] = useState('2024-09-03');
  const [formEnd, setFormEnd] = useState('2024-11-29');
  const [formMaxFactors, setFormMaxFactors] = useState(20);
  const [formWithExp, setFormWithExp] = useState(true);
  // 搜索策略与预算/治理参数（GUI 自定义；后端再次限幅）
  const [formSearchMode, setFormSearchMode] = useState('grpo');
  const [formFdrAlpha, setFormFdrAlpha] = useState(0.10);
  const [formRewardMode, setFormRewardMode] = useState('multi');
  const [formNLenses, setFormNLenses] = useState(6);
  const [formPerLens, setFormPerLens] = useState(2);
  const [formMaxRounds, setFormMaxRounds] = useState(50);
  const [formCPuct, setFormCPuct] = useState(1.4);
  const [formMaxCombo, setFormMaxCombo] = useState(5);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitMsg, setSubmitMsg] = useState('');
  const submitOk = useRef(false);

  // 选中运行的概览（随 runId 变）
  useEffect(() => {
    setLoading(true);
    Promise.all([
      runId ? getManifest(runId) : Promise.resolve(null),
      runId ? getDataQuality(runId) : Promise.resolve(null),
      runId ? getSingleFactor(runId) : Promise.resolve(null),
    ]).then(([mf, q, s]) => {
      setManifest(mf);
      setDq(q && !('error' in (q as unknown as Record<string, unknown>)) ? q : null);
      setSf(s);
      setLoading(false);
    });
  }, [runId]);

  // 运行列表 + 在途任务轮询（运行中需实时刷新进度）
  useEffect(() => {
    let alive = true;
    const pull = async () => {
      const [rs, js] = await Promise.all([getRuns(), getJobs()]);
      if (!alive) return;
      setRuns(rs);
      setJobs(js);
      // 只对运行中的 job 取最新 phase 算进度，避免无谓请求
      const running = js.filter((j) => j.status === 'running');
      const updates = await Promise.all(running.map(async (j) => {
        const rid = j.run_id || j.job_id;
        const resp = await getEvents(rid, 0);
        let idx = -1;
        for (const e of resp?.events ?? []) {
          if (e.phase) { const i = PHASE_ORDER.indexOf(e.phase); if (i > idx) idx = i; }
        }
        return [rid, idx >= 0 ? Math.round(((idx + 1) / PHASE_ORDER.length) * 100) : 0] as const;
      }));
      if (!alive) return;
      setProgress((prev) => { const next = { ...prev }; for (const [rid, p] of updates) next[rid] = p; return next; });
    };
    pull();
    const t = setInterval(pull, 2500);
    return () => { alive = false; clearInterval(t); };
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setSubmitMsg('');
    submitOk.current = false;
    const result = await createRun({
      start: formStart, end: formEnd, max_factors: formMaxFactors, with_experiments: formWithExp,
      search_mode: formSearchMode, fdr_alpha: formFdrAlpha, reward_mode: formRewardMode,
      n_lenses: formNLenses, per_lens: formPerLens, combo_max_rounds: formMaxRounds,
      mcts_c_puct: formCPuct, mcts_max_combo: formMaxCombo,
    });
    if (result?.job_id) {
      submitOk.current = true;
      setSubmitMsg(`已启动：${result.job_id}（可在下方"运行中"查看进度，或点"跳直播"观看）`);
      onRunChange(result.job_id);
      setJobs(await getJobs());
    } else {
      setSubmitMsg('提交失败，请确认后端是否运行。');
    }
    setSubmitting(false);
  };

  const onCancel = async (rid: string) => {
    setBusy((b) => ({ ...b, [rid]: 'cancelling' }));
    const ok = await cancelJob(rid);
    if (!ok) setBusy((b) => { const n = { ...b }; delete n[rid]; return n; });   // 失败回滚乐观态，允许重试
    setJobs(await getJobs());
  };
  const onDelete = async (rid: string) => {
    setBusy((b) => ({ ...b, [rid]: 'deleting' }));
    const ok = await deleteJob(rid);
    if (ok) setJobs((js) => js.filter((j) => (j.run_id || j.job_id) !== rid));
    setBusy((b) => { const n = { ...b }; delete n[rid]; return n; });
  };
  const goLive = (rid: string) => { onRunChange(rid); navigate('/pipeline'); };

  const active = jobs.filter((j) => ACTIVE.has(j.status));
  const topFactor = sf?.ranking?.[0];
  const missingMonths = manifest?.data_meta?.missing_dates_sample ?? [];

  return (
    <div className="view">
      <ViewHeader title="运行管理" subtitle="监控运行中的任务、新建运行、取消与删除、回看历史" />

      <Callout
        what="实时管理 pipeline 运行：运行中任务显示阶段进度，可中途取消（协作式，于当前阶段结束后安全停止）；历史运行可选中查看或删除记录。"
        read={[
          <>“运行中”区显示阶段进度条，点“跳直播”切到全链路时间线观看，点“取消”安全停止。</>,
          <>“历史运行”区点“选中”切换当前运行，点“删除”仅移除任务记录（保留磁盘产物）。</>,
        ]}
        caveat="取消为协作式，于当前阶段/步边界生效，非强制终止；全链路、研究、群体、续跑均支持中途取消。"
      />

      {/* 运行中 / 排队中 */}
      <Card title="运行中 / 排队中" hint={`${active.length} 个`} pad style={{ marginBottom: 20 }}>
        {active.length === 0 ? <Empty msg="当前没有运行中的任务" /> : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {active.map((j) => {
              const rid = j.run_id || j.job_id;
              const meta = STATUS_META[busy[rid] === 'cancelling' ? 'cancelled' : j.status] || STATUS_META.queued;
              const pct = j.status === 'running' ? (progress[rid] ?? 0) : 0;
              const canCancel = ['pipeline', 'react', 'swarm', 'react-continue'].includes(j.kind || 'pipeline');
              return (
                <div key={rid} className="run-row">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                    {j.status === 'running' && <span className="live-dot" />}
                    <span className="mono" style={{ fontSize: 12.5, color: color.accent }}>{rid}</span>
                    <Badge tone="neutral">{kindLabel(j.kind)}</Badge>
                    <Badge tone={busy[rid] === 'cancelling' ? 'warn' : meta.tone}>{busy[rid] === 'cancelling' ? '取消中…' : meta.label}</Badge>
                    <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
                      <button className="btn-ghost" onClick={() => goLive(rid)}>跳直播</button>
                      <button className="btn-ghost" onClick={() => onCancel(rid)}
                              disabled={!canCancel || !!busy[rid]}
                              title={canCancel ? '协作式取消，于当前阶段结束后停止' : '该类型暂不支持中途取消'}>取消</button>
                    </div>
                  </div>
                  {j.status === 'running' && (
                    <div className="run-progress" style={{ marginTop: 8 }}>
                      <div className="run-progress-track"><div className="run-progress-fill" style={{ width: `${pct}%` }} /></div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Card>

      <div className="grid grid-2" style={{ marginBottom: 28 }}>
        <Card title="历史运行" hint={`${runs.length} 条`} pad>
          {runs.length === 0 ? <Empty msg="暂无运行记录" /> : (
            <table className="tbl">
              <thead>
                <tr><th>Run</th><th>区间</th><th>状态</th><th></th></tr>
              </thead>
              <tbody>
                {runs.map((r) => {
                  const st = STATUS_META[r.status || 'done'] || STATUS_META.done;
                  return (
                    <tr key={r.run_id} style={{ background: r.run_id === runId ? color.accentSoft : 'transparent' }}>
                      <td className="mono" style={{ color: color.accent, fontSize: 12 }} title={r.title || r.run_id}>{r.run_id}</td>
                      <td style={{ color: color.textMuted }}>{r.range ? `${r.range[0]} → ${r.range[1]}` : '—'}</td>
                      <td><Badge tone={r.running ? 'accent' : st.tone}>{r.running ? '运行中' : st.label}</Badge></td>
                      <td style={{ whiteSpace: 'nowrap' }}>
                        {r.run_id === runId ? <Badge tone="accent">当前</Badge>
                          : <button className="btn-ghost" onClick={() => onRunChange(r.run_id)}>选中</button>}
                        {!r.running && (
                          <button className="btn-ghost" style={{ marginLeft: 4, color: color.bad }}
                                  disabled={!!busy[r.run_id]} onClick={() => onDelete(r.run_id)}>删除</button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </Card>

        <Card title="新建运行" pad>
          <form onSubmit={handleSubmit}>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, marginBottom: 12 }}>
              <Field label="开始日期">
                <input className="input" type="date" value={formStart} onChange={(e) => setFormStart(e.target.value)} />
              </Field>
              <Field label="结束日期">
                <input className="input" type="date" value={formEnd} onChange={(e) => setFormEnd(e.target.value)} />
              </Field>
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, marginBottom: 12 }}>
              <Field label="最大因子数">
                <input className="input" type="number" min={1} max={100} value={formMaxFactors} onChange={(e) => setFormMaxFactors(+e.target.value)} />
              </Field>
              <Field label="搜索策略">
                <select className="input" value={formSearchMode} onChange={(e) => setFormSearchMode(e.target.value)}>
                  <option value="grpo">GRPO 群体采样</option>
                  <option value="grpo_mcts">MCTS 树搜索</option>
                  <option value="both">两者对比（both）</option>
                </select>
              </Field>
            </div>
            <Field label="FDR 阈值 α（治理 Benjamini-Hochberg，常用 0.05 / 0.10）">
              <input className="input" type="number" min={0.001} max={0.5} step={0.01} value={formFdrAlpha}
                     onChange={(e) => setFormFdrAlpha(+e.target.value)} />
            </Field>

            <button type="button" className="btn-ghost" style={{ margin: '14px 0 4px' }}
                    onClick={() => setShowAdvanced((v) => !v)} aria-expanded={showAdvanced}>
              {showAdvanced ? '⊖ 收起搜索参数' : '⊞ 搜索参数（GRPO 视角数 / MCTS / reward）'}
            </button>
            {showAdvanced && (
              <div style={{ border: `0.5px solid ${color.border}`, borderRadius: 10, padding: 12, marginBottom: 14, background: color.surface2 }}>
                <div style={{ fontSize: 11.5, color: color.textFaint, marginBottom: 10, lineHeight: 1.6 }}>
                  GRPO 视角数=并行 proposer Agent 个数（前 6 个为不同经济视角，超过则按基础视角的多样化副本扩展，
                  各副本错开搜索轨迹以拓宽采样面；重复组合由全局去重消解）。每视角提案数与迭代轮数共同决定搜索预算。
                  MCTS 参数仅在搜索策略含 MCTS 时生效。后端会再次限幅到安全区间。
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, marginBottom: 12 }}>
                  <Field label="GRPO 视角 Agent 数（2-32）">
                    <input className="input" type="number" min={2} max={32} value={formNLenses} onChange={(e) => setFormNLenses(+e.target.value)} />
                  </Field>
                  <Field label="每视角提案数（1-5）">
                    <input className="input" type="number" min={1} max={5} value={formPerLens} onChange={(e) => setFormPerLens(+e.target.value)} />
                  </Field>
                  <Field label="迭代轮数（5-80）">
                    <input className="input" type="number" min={5} max={80} value={formMaxRounds} onChange={(e) => setFormMaxRounds(+e.target.value)} />
                  </Field>
                  <Field label="reward 口径">
                    <select className="input" value={formRewardMode} onChange={(e) => setFormRewardMode(e.target.value)}>
                      <option value="multi">multi（多目标）</option>
                      <option value="sharpe">sharpe</option>
                      <option value="ic_sharpe">ic_sharpe</option>
                      <option value="risk_adjusted">risk_adjusted</option>
                      <option value="significant">significant</option>
                    </select>
                  </Field>
                  <Field label="MCTS 探索系数 c_puct（0.1-4）">
                    <input className="input" type="number" min={0.1} max={4} step={0.1} value={formCPuct} onChange={(e) => setFormCPuct(+e.target.value)} />
                  </Field>
                  <Field label="组合最大因子数（2-8）">
                    <input className="input" type="number" min={2} max={8} value={formMaxCombo} onChange={(e) => setFormMaxCombo(+e.target.value)} />
                  </Field>
                </div>
              </div>
            )}

            <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, margin: '16px 0 18px', fontSize: 14, color: color.text, cursor: 'pointer' }}>
              包含四实验、消融与因子发现
              <span className="switch">
                <input type="checkbox" checked={formWithExp} onChange={(e) => setFormWithExp(e.target.checked)} />
                <span className="track" />
              </span>
            </label>
            <button type="submit" className="btn" disabled={submitting}>
              {submitting ? '启动中…' : '提交运行'}
            </button>
            {submitMsg && <div style={{ marginTop: 10, fontSize: 12, color: submitOk.current ? color.textMuted : color.bad }}>{submitMsg}</div>}
          </form>
        </Card>
      </div>

      {loading ? <LoadingSpinner compact /> : manifest && (
        <>
          <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 14, color: color.text }}>
            当前运行概览 · <span className="mono" style={{ color: color.accent }}>{manifest.run_id}</span>
          </div>
          <div className="grid grid-4" style={{ marginBottom: 16 }}>
            <Stat label="口径版本" value={manifest.caliber_version} tone="accent" mono />
            <Stat
              label="数据覆盖"
              value={<span style={{ fontSize: 14 }}>{manifest.range?.[0]} → {manifest.range?.[1]}</span>}
              sub={`${manifest.data_meta?.trading_days_in_range ?? '—'} 交易日 · ${manifest.data_meta?.n_symbols ?? '—'} 标的`}
            />
            <Stat
              label="最优因子"
              value={<span className="mono" style={{ fontSize: 14, color: color.accent }}>{topFactor?.factor_id ?? '—'}</span>}
              sub={topFactor ? `RankIC ${fmt(topFactor.rank_ic)}` : undefined}
            />
            <Stat
              label="数据质量"
              value={dq ? (dq.ok ? '通过' : '有告警') : '—'}
              tone={dq ? (dq.ok ? 'good' : 'warn') : 'default'}
              sub={dq ? `${(dq.checks ?? []).filter((c) => c.pass).length}/${dq.checks?.length ?? 0} 项检查通过` : undefined}
            />
          </div>

          {missingMonths.length > 0 && (
            <Card pad title="缺失月份提示">
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {missingMonths.map((m) => <Badge key={m} tone="warn">{m}</Badge>)}
              </div>
            </Card>
          )}
        </>
      )}
    </div>
  );
};

const Field: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div>
    <div style={{ fontSize: 12, color: color.textMuted, marginBottom: 5 }}>{label}</div>
    {children}
  </div>
);

export default Dashboard;
