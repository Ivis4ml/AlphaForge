// Agent 运行台：codex 式 loop。左侧回放/直播事件时间线，右侧可交互 artifact 舞台。
// 把"做什么·想了什么·调用什么方法·结果"串成一条叙事，结尾用 artifacts 呈现成果。
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { getEvents, getRuns, createRun, getConfig, getFactorCombo, cancelJob } from '../api';
import type { AgentEvent, RunSummary, FactorCombo } from '../types';
import EventStream from '../components/EventStream';
import ArtifactStage from '../components/ArtifactStage';
import SwarmConstellation from '../components/SwarmConstellation';
import MctsSearchLive from '../components/MctsSearchLive';
import DataFreshnessLive from '../components/DataFreshnessLive';
import { detectSearchMode, effectiveMode } from '../components/searchMode';
import LoadingSpinner from '../components/LoadingSpinner';
import { Badge, Segmented } from '../components/ui';
import { color } from '../theme';
import { PHASE_ORDER, STATUS_META } from '../constants';
import { useSplitPane } from '../hooks/useSplitPane';

interface Props {
  runId: string;
  onRunChange: (id: string) => void;
}

type ArtRef = { type: string; ref: string; title: string };
type Speed = 'slow' | 'fast' | 'instant';
const SPEED_MS: Record<Speed, number> = { slow: 620, fast: 240, instant: 0 };

const AgentRun: React.FC<Props> = ({ runId, onRunChange }) => {
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [visible, setVisible] = useState(0);
  const [playing, setPlaying] = useState(true);
  const [speed, setSpeed] = useState<Speed>('fast');
  const [live, setLive] = useState(false);
  const [status, setStatus] = useState<string>('');
  const [activeRef, setActiveRef] = useState<string>('');
  const [pinned, setPinned] = useState(false);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [showForm, setShowForm] = useState(false);
  const [stopping, setStopping] = useState(false);   // 直播中"停止运行"请求态
  const { ratio: splitRatio, ref: layoutRef, onDragStart: startDrag } = useSplitPane({ key: 'mfa-split', initial: 0.46 });
  const lastSeq = useRef(0);
  const [comboArt, setComboArt] = useState<FactorCombo | null>(null);
  const [procView, setProcView] = useState<'graph' | 'timeline'>(() => {
    try { return (localStorage.getItem('mfa-proc-view') as 'graph' | 'timeline') || 'graph'; } catch { return 'graph'; }
  });
  const setProc = (v: 'graph' | 'timeline') => { setProcView(v); try { localStorage.setItem('mfa-proc-view', v); } catch { /* ignore */ } };

  const summary = useMemo(() => runs.find((r) => r.run_id === runId), [runs, runId]);

  // 拉取运行列表（用于头部元信息）
  useEffect(() => { getRuns().then(setRuns); }, [runId]);

  // 载入事件；若运行仍在进行则进入直播模式
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setEvents([]); setVisible(0); setPinned(false); setActiveRef('');
    lastSeq.current = 0;
    getEvents(runId).then((resp) => {
      if (cancelled || !resp) { setLoading(false); return; }
      setEvents(resp.events);
      lastSeq.current = resp.last_seq;
      setStatus(resp.status);
      setLoading(false);
      if (!resp.done && (resp.status === 'running' || resp.status === 'queued')) {
        setLive(true);
        setVisible(resp.events.length);
        setPlaying(false);
      } else {
        setLive(false);
        setVisible(0);
        setPlaying(true);
      }
    });
    return () => { cancelled = true; };
  }, [runId]);

  // 回放：逐条揭示
  useEffect(() => {
    if (live || !playing) return;
    if (visible >= events.length) { setPlaying(false); return; }
    const t = setTimeout(() => setVisible((v) => Math.min(v + 1, events.length)), SPEED_MS[speed]);
    return () => clearTimeout(t);
  }, [visible, playing, speed, events.length, live]);

  // 直播：轮询新事件
  useEffect(() => {
    if (!live) return;
    const timer = setInterval(async () => {
      const resp = await getEvents(runId, lastSeq.current);
      if (!resp) return;
      if (resp.events.length) {
        setEvents((prev) => [...prev, ...resp.events]);
        lastSeq.current = resp.last_seq;
        setVisible((v) => v + resp.events.length);
      }
      setStatus(resp.status);
      if (resp.done) { setLive(false); getRuns().then(setRuns); }
    }, 1200);
    return () => clearInterval(timer);
  }, [live, runId]);

  // artifact 列表（按出现顺序去重）：artifact 指针挂在任意事件的 artifact 字段上（不限 kind）。
  const artifacts = useMemo<ArtRef[]>(() => {
    const seen = new Set<string>();
    const out: ArtRef[] = [];
    for (const e of events) {
      const a = e.artifact;
      if (a && a.ref && !seen.has(a.ref)) {
        seen.add(a.ref);
        out.push({ type: a.type, ref: a.ref, title: e.title || a.type });
      }
    }
    return out;
  }, [events]);

  // 已揭示事件 + 阶段位置：memo 化（引用稳定），避免每次重渲染重切数组并触发过程列组件级联重算。
  // 必须在任何 early-return 之前声明（hooks 规则）。
  const shownEvents = useMemo(() => events.slice(0, live ? events.length : visible), [events, visible, live]);
  const phaseIdx = useMemo(() => shownEvents.reduce((mx, e) => {
    const i = e.phase ? PHASE_ORDER.indexOf(e.phase) : -1;
    return i > mx ? i : mx;
  }, -1), [shownEvents]);

  // factor_combo 产物就绪时拉取，供星座的 done 描金（pareto_front[0]）与外环精确轮次；取不到则退化为不描金。
  const hasCombo = useMemo(() => artifacts.some((a) => a.ref === 'factor_combo'), [artifacts]);
  useEffect(() => {
    if (!hasCombo) { setComboArt(null); return; }
    let cancelled = false;
    getFactorCombo(runId).then((c) => { if (!cancelled) setComboArt(c && !c.error ? c : null); });
    return () => { cancelled = true; };
  }, [hasCombo, runId]);

  // 舞台自动跟随：揭示到某 artifact 时切换（除非用户手动锁定）
  useEffect(() => {
    if (pinned) return;
    const shown = events.slice(0, visible);
    let lastRef = '';
    for (const e of shown) if (e.artifact?.ref) lastRef = e.artifact.ref;
    if (lastRef) setActiveRef(lastRef);
    else if (!activeRef && artifacts.length) setActiveRef(artifacts[0].ref);
  }, [visible, events, artifacts, pinned, activeRef]);

  const selectArtifact = (ref: string) => { setActiveRef(ref); setPinned(true); };

  const replay = () => { setVisible(0); setPlaying(true); setPinned(false); };

  // 直播中停止运行：调用后端协作式取消；失败则复位按钮（成功后 live 转 false、live 控制条自然消失）。
  const stopRun = async () => {
    setStopping(true);
    const ok = await cancelJob(runId);
    if (!ok) setStopping(false);
  };

  if (loading) return <div className="view"><LoadingSpinner label="载入运行事件…" /></div>;

  if (events.length === 0) {
    return (
      <div className="view">
        <div className="card card-pad" style={{ marginBottom: 16 }}>
          <div style={{ fontSize: 20, fontWeight: 700, letterSpacing: '-0.015em', marginBottom: 6 }}>
            分钟因子 · Agent 运行台
          </div>
          <div style={{ fontSize: 13.5, color: color.textMuted, lineHeight: 1.7 }}>
            这里把因子研究做成一条可观察的 agent 流程：数据 → 因子 → 36 组合回测 → 回归显著性 →
            交易（买入/持有/次日卖出）→ 治理 → 搜寻 → 发现 → 舆情 → 实验。运行后，左侧时间线逐步展开
            "做什么·想了什么·调用什么方法·结果"，右侧用可交互 artifacts 呈现交易动画、AB 回测、显著性、
            因子卡、舆情与分钟线。当前所选运行没有事件流（可能是旧版运行）。
          </div>
        </div>
        <NewRunForm runId={runId} onRunChange={onRunChange} show onToggle={() => {}} />
        <div className="empty" style={{ marginTop: 12 }}>
          点击上方「运行」生成带时间线的新运行；或用顶部运行选择器切到带时间线的运行；旧产物可在左侧「深入分析」查看。
        </div>
      </div>
    );
  }

  const done = !live && visible >= events.length;
  // 步骤进度：shownEvents/phaseIdx 已在上方 memo 化（引用稳定）；此处仅做 O(1) 派生。
  const progressPct = phaseIdx >= 0 ? Math.round(((phaseIdx + 1) / PHASE_ORDER.length) * 100) : 0;
  const curPhase = phaseIdx >= 0 ? PHASE_ORDER[phaseIdx] : '';
  const graphIsMcts = effectiveMode(detectSearchMode(shownEvents, comboArt)) === 'grpo_mcts';   // 过程图类型（GRPO 编排拓扑 / MCTS 搜索树）
  // #6 当前步骤叙述：取最新一条已显示事件的标题 + 思考/细节摘要，让用户随进度条知道"此刻在做什么"，不丢上下文
  const latestEvt = shownEvents.length ? shownEvents[shownEvents.length - 1] : null;
  const narrateSub = latestEvt ? (latestEvt.thinking || latestEvt.detail || '') : '';
  const narrateSubShort = narrateSub.length > 110 ? `${narrateSub.slice(0, 110).replace(/\s+\S*$/, '')}…` : narrateSub;
  return (
    <div className="agent-layout" ref={layoutRef} style={{ gridTemplateColumns: `${splitRatio}fr 14px ${1 - splitRatio}fr`, gap: 0 }}>
      {/* 左：时间线 */}
      <div className="agent-stream">
        <div className="run-bar">
          <div className="run-meta">
            {live && <span className="live-dot" />}
            <span style={{ fontWeight: 700, fontSize: 15, letterSpacing: '-0.015em' }}>
              {summary?.title || (live ? '运行中' : '运行回放')}
            </span>
            {summary?.title && <span style={{ fontSize: 11.5, color: color.textFaint }}>{live ? '运行中' : '回放'}</span>}
            {/* 行情粒度已移入全局状态条，避免重复 */}
            {(summary?.top_factor || (typeof summary?.top_factor === 'object')) && (
              <Badge tone="accent">最优因子 {typeof summary?.top_factor === 'string' ? summary?.top_factor : ''}</Badge>
            )}
            {!live && status && (
              <Badge tone={(STATUS_META[status]?.tone as 'good' | 'bad' | 'warn' | 'accent' | 'neutral') || (status === 'error' ? 'bad' : 'neutral')}>
                {STATUS_META[status]?.label || status}
              </Badge>
            )}
          </div>
        </div>

        {live && (
          <div className="run-bar" style={{ marginBottom: 16 }}>
            <span style={{ fontSize: 12, color: color.textMuted }}>分析进行中，可随时停止</span>
            <button className="btn-ghost danger" style={{ marginLeft: 'auto' }} onClick={stopRun} disabled={stopping}>
              {stopping ? '停止中…' : '■ 停止运行'}
            </button>
          </div>
        )}

        {!live && (
          <div className="run-bar" style={{ marginBottom: 16 }}>
            <button className="btn-ghost" onClick={replay}>⏮ 重新播放</button>
            <button className="btn-ghost" onClick={() => setPlaying((p) => !p)} disabled={done}>
              {done ? '已结束' : playing ? '⏸ 暂停' : '▶ 继续'}
            </button>
            <Segmented
              value={speed}
              onChange={(s) => { setSpeed(s); if (s === 'instant') setVisible(events.length); }}
              options={[{ key: 'slow', label: '慢放' }, { key: 'fast', label: '快放' }, { key: 'instant', label: '即时' }]}
            />
            <span className="mono" style={{ fontSize: 12, color: color.textFaint }}>
              {Math.min(visible, events.length)} / {events.length}
            </span>
            <button className="btn-ghost" style={{ marginLeft: 'auto' }} onClick={() => setShowForm((s) => !s)}>
              {showForm ? '收起' : '＋ 运行新分析'}
            </button>
          </div>
        )}

        {showForm && !live && <NewRunForm runId={runId} onRunChange={onRunChange} show onToggle={() => setShowForm(false)} />}

        {events.length > 0 && (
          <div className="run-progress">
            <div className="run-progress-head">
              <span>步骤 {Math.max(0, phaseIdx) + 1}/{PHASE_ORDER.length} · {curPhase || '准备中'}</span>
              <span className="mono">{progressPct}%</span>
            </div>
            <div className="run-progress-track"><div className="run-progress-fill" style={{ width: `${progressPct}%` }} /></div>
            {latestEvt && (
              <div className="run-progress-now" title={narrateSub || latestEvt.title}>
                <span className="rpn-k">{live && !done ? '正在' : '当前'}</span>
                <span className="rpn-title">{latestEvt.title || curPhase || '准备中'}</span>
                {narrateSubShort && <span className="rpn-sub">{narrateSubShort}</span>}
              </div>
            )}
          </div>
        )}

        <div className="group-header" style={{ paddingLeft: 0, paddingBottom: 6, display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', rowGap: 6 }}>
          <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            PROCESS · 过程
            {procView === 'graph' && (
              <Badge tone="accent">{curPhase === '数据新鲜度' ? '数据新鲜度' : graphIsMcts ? 'MCTS 搜索树' : 'GRPO 编排拓扑'}</Badge>
            )}
          </span>
          <Segmented value={procView} onChange={setProc}
                     options={[{ key: 'graph', label: '编排图' }, { key: 'timeline', label: '时间线' }]} />
        </div>
        {procView === 'graph' && (curPhase === '数据新鲜度'
          ? <DataFreshnessLive key={`fresh-${runId}`} events={shownEvents} live={live} />
          : graphIsMcts
            ? <MctsSearchLive key={`mcts-${runId}`} events={shownEvents} live={live} revealed={done} combo={comboArt} progress={progressPct / 100} />
            : <SwarmConstellation key={`cons-${runId}`} events={shownEvents} live={live} revealed={done} combo={comboArt} progress={progressPct / 100} />)}
        <EventStream key={`stream-${runId}`} events={events} visible={live ? events.length : visible} activeArtifact={activeRef} onArtifact={(e) => e.artifact && selectArtifact(e.artifact.ref)} />

        {live && !done && <LiveRunningIndicator lastSeq={events.length ? events[events.length - 1].seq : 0} />}

        {done && (
          <div style={{ textAlign: 'center', color: color.textFaint, fontSize: 12.5, padding: '14px 0' }}>
            — 时间线结束 · 共 {events.length} 个事件 —
          </div>
        )}
      </div>

      {/* 可拖拽分隔条 */}
      <div className="split-handle" onMouseDown={startDrag} title="拖拽调节左右宽度" />

      {/* 右：artifact 舞台 */}
      <div className="agent-stage">
        <div className="group-header" style={{ paddingLeft: 0, paddingBottom: 6 }}>ARTIFACT · 产物</div>
        <ArtifactStage runId={runId} artifacts={artifacts} active={activeRef} onSelect={selectArtifact} combo={comboArt} />
      </div>
    </div>
  );
};

// 直播运行指示：在最后一个事件之后显示"运行中 + 自上一步以来的秒数"，告知用户长步骤仍在推进（#6）
const LiveRunningIndicator: React.FC<{ lastSeq: number }> = ({ lastSeq }) => {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    setElapsed(0);
    const t = window.setInterval(() => setElapsed((e) => e + 1), 1000);
    return () => window.clearInterval(t);
  }, [lastSeq]);
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '12px 14px', marginTop: 6,
      background: color.surface, borderRadius: 12, boxShadow: 'var(--shadow-card)' }}>
      <span className="working-dot" />
      <span style={{ fontSize: 13, color: color.text, fontWeight: 500, whiteSpace: 'nowrap' }}>智能体运行中…</span>
      <div className="working-bar" style={{ flex: 1 }} />
      <span className="mono" style={{ fontSize: 12, color: elapsed > 20 ? color.warn : color.textFaint, whiteSpace: 'nowrap' }}>
        本步 {elapsed}s{elapsed > 20 ? ' · 大步骤耗时较长，仍在运行' : ''}
      </span>
    </div>
  );
};

// 运行新分析表单：区间 + 因子池 + 模型(LLM 始终开启) + 组合搜索算法 + reward 口径 + FDR 阈值 + 四实验
const REWARD_OPTS: Array<{ v: string; label: string }> = [
  { v: 'multi', label: '多目标（IC/Sharpe/显著性/回撤/换手）' },
  { v: 'sharpe', label: '仅净 Sharpe' },
  { v: 'ic_sharpe', label: '样本外 IC + 净 Sharpe' },
  { v: 'risk_adjusted', label: '风险调整（Sharpe/回撤/换手）' },
  { v: 'significant', label: '偏重显著性（IC/Sharpe/NW t）' },
];

const Field: React.FC<{ label: string; hint?: string; children: React.ReactNode }> = ({ label, hint, children }) => (
  <label style={{ display: 'flex', flexDirection: 'column', gap: 3, fontSize: 11.5, color: color.textMuted }}>
    <span>{label}{hint && <span style={{ color: color.textFaint, marginLeft: 4 }}>· {hint}</span>}</span>
    {children}
  </label>
);

const NewRunForm: React.FC<{ runId: string; onRunChange: (id: string) => void; show: boolean; onToggle: () => void }> = ({ onRunChange }) => {
  const [start, setStart] = useState('2025-06-01');
  const [end, setEnd] = useState('2025-07-31');
  const [maxFactors, setMaxFactors] = useState('12');
  const [withExp, setWithExp] = useState(true);
  const [refreshCrawl, setRefreshCrawl] = useState(true);   // 运行前实时增量爬取舆情（默认开）
  const [crawlCap, setCrawlCap] = useState('60');           // 单次增量上限（天）
  const [searchMode, setSearchMode] = useState('grpo');
  const [rewardMode, setRewardMode] = useState('multi');
  const [fdrAlpha, setFdrAlpha] = useState('0.10');
  const [model, setModel] = useState('');
  const [models, setModels] = useState<Array<{ id: string; label: string }>>([]);
  // 精细搜索参数（GRPO 视角数/每视角提案数/迭代轮数 + MCTS 探索系数/组合最大因子数）；后端再次限幅
  const [nLenses, setNLenses] = useState('6');
  const [perLens, setPerLens] = useState('2');
  const [maxRounds, setMaxRounds] = useState('50');
  const [cPuct, setCPuct] = useState('1.4');
  const [maxCombo, setMaxCombo] = useState('5');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [msg, setMsg] = useState('');

  useEffect(() => {
    getConfig().then((c) => {
      if (!c) return;
      setModels(c.models || []);
      setModel((m) => m || c.react_default_model || (c.models?.[0]?.id ?? ''));
    });
  }, []);

  const submit = async () => {
    setSubmitting(true); setMsg('');
    const res = await createRun({
      start, end,
      max_factors: maxFactors ? Number(maxFactors) : undefined,
      with_experiments: withExp, use_llm: true, search_mode: searchMode,
      reward_mode: rewardMode, fdr_alpha: Number(fdrAlpha), model,
      n_lenses: Number(nLenses), per_lens: Number(perLens), combo_max_rounds: Number(maxRounds),
      mcts_c_puct: Number(cPuct), mcts_max_combo: Number(maxCombo),
      refresh_crawl: refreshCrawl, crawl_cap_days: Number(crawlCap),
    });
    setSubmitting(false);
    if (res?.job_id) { setMsg('已启动，切换到直播…'); onRunChange(res.job_id); }
    else setMsg('启动失败，请确认后端已运行');
  };

  return (
    <div className="card card-pad" style={{ marginBottom: 16 }}>
      <div style={{ fontWeight: 600, marginBottom: 12 }}>运行新分析 <span style={{ fontSize: 11.5, color: color.textFaint, fontWeight: 400 }}>· LLM 始终开启，下方选模型</span></div>
      <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', alignItems: 'flex-end' }}>
        <Field label="区间起"><input className="input" style={{ width: 120 }} value={start} onChange={(e) => setStart(e.target.value)} /></Field>
        <Field label="区间止"><input className="input" style={{ width: 120 }} value={end} onChange={(e) => setEnd(e.target.value)} /></Field>
        <Field label="因子池上限" hint="基础因子按|IC|取前N，空=全部">
          <input className="input" style={{ width: 90 }} value={maxFactors} onChange={(e) => setMaxFactors(e.target.value)} placeholder="全部" />
        </Field>
        <Field label="LLM 模型">
          <select className="input" style={{ width: 'auto' }} value={model} onChange={(e) => setModel(e.target.value)}>
            {models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
          </select>
        </Field>
        <Field label="组合搜索算法">
          <select className="input" style={{ width: 'auto' }} value={searchMode} onChange={(e) => setSearchMode(e.target.value)}>
            <option value="grpo">GRPO 群体采样</option>
            <option value="grpo_mcts">MCTS 树搜索</option>
            <option value="both">两者对比</option>
          </select>
        </Field>
        <Field label="reward 口径">
          <select className="input" style={{ width: 'auto' }} value={rewardMode} onChange={(e) => setRewardMode(e.target.value)}>
            {REWARD_OPTS.map((o) => <option key={o.v} value={o.v}>{o.label}</option>)}
          </select>
        </Field>
        <Field label="FDR 阈值 α" hint="多重检验错误发现率，可自定义（常用 0.05 / 0.10）">
          <input className="input" style={{ width: 90 }} type="number" min={0.001} max={0.5} step={0.01}
                 value={fdrAlpha} onChange={(e) => setFdrAlpha(e.target.value)} />
        </Field>
        <label style={{ fontSize: 12.5, display: 'flex', gap: 6, alignItems: 'center', paddingBottom: 7 }}>
          <input type="checkbox" checked={withExp} onChange={(e) => setWithExp(e.target.checked)} /> 四实验
        </label>
        <label style={{ fontSize: 12.5, display: 'flex', gap: 6, alignItems: 'center', paddingBottom: 7 }}
               title="运行前实时调用 crawler 比对 overlap，按需增量补抓舆情（补窗口缺口+最近尾部）">
          <input type="checkbox" checked={refreshCrawl} onChange={(e) => setRefreshCrawl(e.target.checked)} /> 运行前增量爬取舆情
        </label>
        <button type="button" className="btn-ghost" style={{ marginBottom: 1 }} onClick={() => setShowAdvanced((v) => !v)} aria-expanded={showAdvanced}>
          {showAdvanced ? '⊖ 搜索参数' : '⊞ 搜索参数'}
        </button>
        <button className="btn" onClick={submit} disabled={submitting} style={{ marginBottom: 1 }}>{submitting ? '启动中…' : '运行'}</button>
        {msg && <span style={{ fontSize: 12, color: color.textMuted, paddingBottom: 7 }}>{msg}</span>}

        {showAdvanced && (
          <div style={{ flexBasis: '100%', display: 'flex', gap: 16, flexWrap: 'wrap', alignItems: 'flex-end', marginTop: 4, paddingTop: 12, borderTop: `0.5px solid ${color.border}` }}>
            <span style={{ flexBasis: '100%', fontSize: 11.5, color: color.textFaint, lineHeight: 1.6 }}>
              GRPO 视角数=并行 proposer Agent 个数（前 6 个为不同经济视角，超过则按基础视角的多样化副本扩展、错开搜索轨迹拓宽采样面，重复组合自动去重）；MCTS 参数仅在搜索算法含 MCTS 时生效；后端会再次限幅。
            </span>
            <Field label="GRPO 视角数" hint="2-32">
              <input className="input" style={{ width: 72 }} type="number" min={2} max={32} value={nLenses} onChange={(e) => setNLenses(e.target.value)} />
            </Field>
            <Field label="每视角提案数" hint="1-5">
              <input className="input" style={{ width: 72 }} type="number" min={1} max={5} value={perLens} onChange={(e) => setPerLens(e.target.value)} />
            </Field>
            <Field label="迭代轮数" hint="5-80">
              <input className="input" style={{ width: 80 }} type="number" min={5} max={80} value={maxRounds} onChange={(e) => setMaxRounds(e.target.value)} />
            </Field>
            <Field label="MCTS 探索系数 c_puct" hint="0.1-4，越大越偏探索">
              <input className="input" style={{ width: 86 }} type="number" min={0.1} max={4} step={0.1} value={cPuct} onChange={(e) => setCPuct(e.target.value)} />
            </Field>
            <Field label="组合最大因子数" hint="2-8，MCTS 树深上限">
              <input className="input" style={{ width: 86 }} type="number" min={2} max={8} value={maxCombo} onChange={(e) => setMaxCombo(e.target.value)} />
            </Field>
            <Field label="增量爬取上限" hint="天，1-120；优先补最近尾部">
              <input className="input" style={{ width: 86 }} type="number" min={1} max={120} value={crawlCap} onChange={(e) => setCrawlCap(e.target.value)} disabled={!refreshCrawl} />
            </Field>
          </div>
        )}
      </div>
    </div>
  );
};

export default AgentRun;
