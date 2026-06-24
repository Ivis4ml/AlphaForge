// 事件流：把引擎发出的 events.jsonl 渲染成 codex 式的 loop 时间线。
// 逐步展开"思考 / 工具·方法 / 结果 / 门控 / artifact"，artifact 可点击切换到右侧舞台。
// Round 12：加工具条（搜索 / 类型筛选 / 级别筛选 / 审计统计 / 复制审计轨迹 / 清除）+ 长列表窗口化；
// 这些层叠在 events.slice(0, visible) 之上，不改变 live/回放的可见条数机制，也不动 R5 Reasoning 折叠。
import React, { useContext, useDeferredValue, useEffect, useMemo, useState } from 'react';
import type { AgentEvent } from '../types';
import { writeClipboard } from '../clipboard';
import ManualCopyFallback from './ManualCopyFallback';
import { useReasoningMode, type ReasoningMode } from './useReasoningMode';

// 全局推理展开模式（compact/expanded）经 context 下发到每个 Reasoning 块，控制其默认开合。
const ReasoningModeContext = React.createContext<ReasoningMode>('compact');

const WINDOW_AT = 180;   // 已显示事件超过此数则窗口化（仅渲染末尾 TAIL 条）
const TAIL = 120;        // 窗口化时保留的尾部条数
const TOOLBAR_AT = 6;    // 已显示事件达到此数才出工具条（早期/极短运行不打扰）

const KIND_OPTIONS: Array<{ v: string; l: string }> = [
  { v: 'all', l: '全部类型' }, { v: 'phase', l: '阶段' }, { v: 'think', l: '思考' },
  { v: 'tool', l: '工具' }, { v: 'result', l: '结果' }, { v: 'gate', l: '门控' },
  { v: 'artifact', l: '产物' }, { v: 'warn', l: '警告' }, { v: 'info', l: '信息' },
];
const LEVEL_OPTIONS: Array<{ v: string; l: string }> = [
  { v: 'all', l: '全部级别' }, { v: 'issue', l: '风险(warn/bad)' },
  { v: 'good', l: 'good' }, { v: 'warn', l: 'warn' }, { v: 'bad', l: 'bad' }, { v: 'info', l: 'info' },
];

const searchCache = new WeakMap<AgentEvent, string>();   // 事件对象稳定，预拼接搜索串只算一次（连续输入不重复构建）
function eventSearchText(ev: AgentEvent): string {
  const cached = searchCache.get(ev);
  if (cached !== undefined) return cached;
  const parts: Array<unknown> = [ev.seq, ev.ts, ev.kind, ev.level, ev.title, ev.phase, ev.method,
    ev.thinking, ev.detail, ev.worker, ev.artifact?.type, ev.artifact?.ref];
  if (ev.metrics) for (const [k, v] of Object.entries(ev.metrics)) { parts.push(k); parts.push(v); }
  const text = parts.filter((x) => x !== null && x !== undefined && x !== '').join(' ').toLowerCase();
  searchCache.set(ev, text);
  return text;
}

function eventMatches(ev: AgentEvent, kind: string, level: string, q: string): boolean {
  if (kind !== 'all' && ev.kind !== kind) return false;
  const lev = ev.level || 'info';
  if (level === 'issue') {
    if (!(lev === 'warn' || lev === 'bad' || ev.kind === 'warn')) return false;
  } else if (level !== 'all' && lev !== level) return false;
  if (q && !eventSearchText(ev).includes(q)) return false;
  return true;
}

// 可展开/收起的推理段：较长的 Agent 推理默认折叠为一行预览，点击展开全文；短文本直接内联。
const REASON_COLLAPSE_AT = 96;   // 超过此长度才折叠（避免短句也加控件）
const Reasoning: React.FC<{ text: string; className?: string; kicker?: string }> = ({ text, className, kicker }) => {
  const long = text.length > REASON_COLLAPSE_AT;
  const mode = useContext(ReasoningModeContext);
  const [open, setOpen] = useState(mode === 'expanded');
  const [copyMsg, setCopyMsg] = useState('');
  useEffect(() => { setOpen(mode === 'expanded'); }, [mode]);   // 全局切换时同步默认开合（用户随后可单条覆盖）
  if (!long) {
    return <div className={className}>{kicker && <span className="think-kicker">{kicker}</span>}{text}</div>;
  }
  const preview = text.slice(0, REASON_COLLAPSE_AT).replace(/\s+\S*$/, '') + '…';
  const copy = async () => { const ok = await writeClipboard(text); setCopyMsg(ok ? '已复制' : '失败'); window.setTimeout(() => setCopyMsg(''), 1200); };
  return (
    <div className={className}>
      <button className="reason-toggle" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        <span className="reason-chev">{open ? '▾' : '▸'}</span>
        {kicker ? <span className="think-kicker" style={{ marginRight: 0 }}>{kicker}</span> : <span className="reason-label">推理</span>}
        {!open && <span className="reason-preview">{preview}</span>}
      </button>
      {open && (
        <div className="reason-full">
          {text}
          <button className="reason-copy" onClick={copy} title="复制推理文本">{copyMsg || '复制'}</button>
        </div>
      )}
    </div>
  );
};

const ARTIFACT_LABEL: Record<string, string> = {
  trade_tape: '交易动画',
  portfolio: '组合构建',
  factor_combo: 'GRPO 组合搜索',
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
  react_section: '中间产物',
};

function fmtMetric(v: number | string | boolean | null): string {
  if (v === null || v === undefined) return '—';
  if (typeof v === 'boolean') return v ? '是' : '否';
  if (typeof v === 'number') {
    if (Number.isInteger(v)) return String(v);
    return Math.abs(v) < 1 ? v.toFixed(4) : v.toFixed(2);
  }
  return String(v);
}

const MetricChips: React.FC<{ metrics?: Record<string, number | string | boolean | null> }> = ({ metrics }) => {
  if (!metrics) return null;
  const entries = Object.entries(metrics).filter(([, v]) => v !== null && v !== undefined && v !== '');
  if (entries.length === 0) return null;
  return (
    <div className="metric-row">
      {entries.map(([k, v]) => {
        let tone = '';
        if (typeof v === 'boolean') tone = v ? 'good' : 'warn';
        else if (typeof v === 'number' && /ic|t$|t值|斜率|收益|return/i.test(k)) tone = v >= 0 ? 'good' : 'bad';
        return (
          <span key={k} className={`metric-chip ${tone}`}>
            <span className="mk">{k}</span>
            <span className="mv">{fmtMetric(v)}</span>
          </span>
        );
      })}
    </div>
  );
};

const EventBody: React.FC<{ ev: AgentEvent; active?: boolean; onArtifact?: (ev: AgentEvent) => void }> = ({ ev, active, onArtifact }) => {
  switch (ev.kind) {
    case 'phase':
      return (
        <div>
          <div className="section-eyebrow">
            <span className="eb-title">{ev.title}</span>
            <span className="eb-line" />
            {ev.phase && <span className="eb-src">{ev.phase}</span>}
          </div>
          {ev.thinking && <Reasoning text={ev.thinking} className="phase-sub" />}
          <MetricChips metrics={ev.metrics} />
        </div>
      );
    case 'think':
      return (
        <div className="think-bubble">
          <Reasoning text={ev.thinking || ev.detail || ''} kicker={`✦ ${ev.title || '思考'}`} />
        </div>
      );
    case 'tool':
      return (
        <div className="tool-card">
          <div className="tool-head">
            <span style={{ color: 'var(--label-tertiary)' }}>⚙</span>
            <span className="tool-name">{ev.title}</span>
            {ev.method && <span className="method-chip">{ev.method}</span>}
          </div>
          {(ev.thinking || ev.detail) && <Reasoning text={ev.thinking || ev.detail || ''} className="tool-think" />}
          <MetricChips metrics={ev.metrics} />
        </div>
      );
    case 'result':
      return (
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 7, fontSize: 13.5, fontWeight: 600 }}>
            <span style={{ color: 'var(--green)' }}>▸</span>
            {ev.title}
          </div>
          {ev.detail && <div style={{ fontSize: 12.5, color: 'var(--label-secondary)', marginTop: 3 }}>{ev.detail}</div>}
          <MetricChips metrics={ev.metrics} />
        </div>
      );
    case 'gate':
      return (
        <div>
          <div className="gate-line">
            <span className={`gate-pill ${ev.level || 'info'}`}>
              {ev.level === 'good' ? '✓' : ev.level === 'bad' || ev.level === 'warn' ? '◆' : '◆'} {ev.title}
            </span>
            {ev.detail && <span className="gate-reason">{ev.detail}</span>}
          </div>
          <MetricChips metrics={ev.metrics} />
        </div>
      );
    case 'artifact':
      return null; // handled at row level
    default:
      return (
        <div style={{ fontSize: 12.5, color: 'var(--label-secondary)' }}>
          {ev.title}
          {ev.detail && <span style={{ marginLeft: 6, color: 'var(--label-tertiary)' }}>{ev.detail}</span>}
        </div>
      );
  }
};

const dotClass = (ev: AgentEvent): string => {
  if (ev.level === 'good') return 'good';
  if (ev.level === 'warn') return 'warn';
  if (ev.level === 'bad') return 'bad';
  if (ev.kind === 'phase' || ev.kind === 'tool' || ev.kind === 'artifact') return 'accent';
  return '';
};

// ---- 复制审计轨迹的 markdown ----
function fmtMetricsMd(metrics?: Record<string, number | string | boolean | null>): string {
  if (!metrics) return '';
  const e = Object.entries(metrics).filter(([, v]) => v !== null && v !== undefined && v !== '');
  return e.map(([k, v]) => `${k}=${fmtMetric(v)}`).join(', ');
}
function eventMarkdown(ev: AgentEvent): string {
  const lines = [`## #${ev.seq} · ${ev.kind}${ev.level && ev.level !== 'info' ? ` · ${ev.level}` : ''} · ${ev.title || ''}`];
  if (ev.ts) lines.push(`- 时间: ${ev.ts}`);
  if (ev.phase) lines.push(`- 阶段: ${ev.phase}`);
  if (ev.method) lines.push(`- 方法: ${ev.method}`);
  if (ev.worker != null) lines.push(`- worker: ${ev.worker}`);
  if (ev.thinking) lines.push(`- 推理: ${ev.thinking}`);
  if (ev.detail && ev.detail !== ev.thinking) lines.push(`- 细节: ${ev.detail}`);
  const md = fmtMetricsMd(ev.metrics);
  if (md) lines.push(`- 指标: ${md}`);
  if (ev.artifact) lines.push(`- 产物: ${ev.artifact.type}/${ev.artifact.ref}`);
  return lines.join('\n');
}
function auditTrailMarkdown(filtered: AgentEvent[], shownCount: number, total: number, kind: string, level: string, q: string): string {
  const fl: string[] = [];
  if (kind !== 'all') fl.push(`类型=${kind}`);
  if (level !== 'all') fl.push(`级别=${level}`);
  if (q) fl.push(`搜索="${q}"`);
  return [
    '# Agent 事件审计轨迹',
    `> 事件: ${filtered.length} 条(当前筛选) / ${shownCount} 条已显示 / ${total} 条总计`,
    `> 筛选: ${fl.length ? fl.join(' · ') : '无'}`,
    '',
    filtered.map(eventMarkdown).join('\n\n'),
  ].join('\n');
}

const EventRow: React.FC<{ ev: AgentEvent; activeArtifact?: string; onArtifact?: (ev: AgentEvent) => void }> = ({ ev, activeArtifact, onArtifact }) => {
  const art = ev.artifact;
  const label = art ? (ARTIFACT_LABEL[art.type] || ARTIFACT_LABEL[art.ref] || art.type) : '';
  return (
    <div className={`evt evt-${ev.kind}`}>
      <span className={`evt-dot ${dotClass(ev)}`} />
      <EventBody ev={ev} active={activeArtifact === art?.ref} onArtifact={onArtifact} />
      {art && (
        <div
          className={`artifact-anchor ${activeArtifact === art.ref ? 'active' : ''}`}
          style={{ marginTop: 8 }}
          onClick={() => onArtifact?.(ev)}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onArtifact?.(ev); } }}
        >
          <span className="ai">◳</span>
          <div style={{ minWidth: 0 }}>
            <div className="at">查看 {label}</div>
            <div className="ad">产物就绪 · 点击在右侧 artifact 舞台打开</div>
          </div>
        </div>
      )}
    </div>
  );
};

const EventStream: React.FC<{
  events: AgentEvent[];
  visible: number;
  activeArtifact?: string;
  onArtifact?: (ev: AgentEvent) => void;
}> = ({ events, visible, activeArtifact, onArtifact }) => {
  const [query, setQuery] = useState('');
  const [kindFilter, setKindFilter] = useState('all');
  const [levelFilter, setLevelFilter] = useState('all');
  const [expanded, setExpanded] = useState(false);
  const [copyState, setCopyState] = useState<'idle' | 'ok' | 'failed'>('idle');
  const [manualCopyText, setManualCopyText] = useState('');
  const [reasonMode, setReasonMode] = useReasoningMode('compact');
  const deferredQuery = useDeferredValue(query);
  const nq = deferredQuery.trim().toLowerCase();

  // 基集仍是 events.slice(0, visible)：保留 live(全显) / 回放(逐步递进) 的可见条数机制不变。
  const shown = useMemo(() => events.slice(0, visible), [events, visible]);
  const filtered = useMemo(() => shown.filter((ev) => eventMatches(ev, kindFilter, levelFilter, nq)), [shown, kindFilter, levelFilter, nq]);
  const filtersActive = kindFilter !== 'all' || levelFilter !== 'all' || nq !== '';

  // 统计基于当前筛选结果（无筛选时 filtered===shown），与"事件 N/M"口径一致。
  const stats = useMemo(() => {
    let reasoning = 0, artifacts = 0, issues = 0;
    for (const ev of filtered) {
      if (ev.thinking || ev.detail) reasoning += 1;
      if (ev.artifact) artifacts += 1;
      const lev = ev.level || 'info';
      if (lev === 'warn' || lev === 'bad' || ev.kind === 'warn') issues += 1;
    }
    return { reasoning, artifacts, issues };
  }, [filtered]);

  // 窗口化：未展开且超阈值时仅渲染尾部 TAIL 条（筛选态同样生效，防低选择性筛选全量渲染）；
  // active artifact 若落在被折叠区单独补渲（不丢上下文）。展开可逆。
  const windowable = filtered.length > WINDOW_AT;
  const shouldWindow = windowable && !expanded;
  const rendered = shouldWindow ? filtered.slice(filtered.length - TAIL) : filtered;
  const hiddenCount = filtered.length - rendered.length;
  const activeHidden = useMemo(() => {
    if (!shouldWindow || !activeArtifact) return undefined;
    return filtered.slice(0, filtered.length - TAIL).find((ev) => ev.artifact?.ref === activeArtifact);
  }, [shouldWindow, filtered, activeArtifact]);

  const clearFilters = () => { setQuery(''); setKindFilter('all'); setLevelFilter('all'); };
  const copyAudit = async () => {
    const md = auditTrailMarkdown(filtered, shown.length, events.length, kindFilter, levelFilter, query.trim());
    const ok = await writeClipboard(md);
    setCopyState(ok ? 'ok' : 'failed');
    setManualCopyText(ok ? '' : md);
    window.setTimeout(() => setCopyState('idle'), 1400);
  };

  const showToolbar = shown.length >= TOOLBAR_AT;

  return (
   <ReasoningModeContext.Provider value={reasonMode}>
    <div>
      {showToolbar && (
        <div className="stream-toolbar" role="search" aria-label="事件流筛选">
          <input className="stream-search input" placeholder="搜索事件 / 阶段 / 方法 / 指标…" value={query}
                 onChange={(e) => setQuery(e.target.value)} aria-label="搜索事件" />
          <select className="stream-filter input" value={kindFilter} onChange={(e) => setKindFilter(e.target.value)} aria-label="类型筛选">
            {KIND_OPTIONS.map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
          </select>
          <select className="stream-filter input" value={levelFilter} onChange={(e) => setLevelFilter(e.target.value)} aria-label="级别筛选">
            {LEVEL_OPTIONS.map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
          </select>
          <span className="stream-stats">
            <span>{filtersActive ? `${filtered.length}/${shown.length}` : shown.length} 事件</span>
            <span>{stats.reasoning} 推理</span>
            <span>{stats.artifacts} 产物</span>
            <span className={stats.issues ? 'warn' : ''}>{stats.issues} 风险</span>
          </span>
          <button className="btn-ghost" onClick={() => setReasonMode(reasonMode === 'expanded' ? 'compact' : 'expanded')}
                  title="展开/收起全部推理（记忆偏好）">
            {reasonMode === 'expanded' ? '收起推理' : '展开推理'}
          </button>
          <button className={`btn-ghost ${copyState !== 'idle' ? copyState : ''}`} onClick={copyAudit}
                  title="复制当前筛选下的事件审计轨迹(Markdown)">
            {copyState === 'ok' ? '已复制' : copyState === 'failed' ? '失败' : '复制审计'}
          </button>
          {filtersActive && <button className="btn-ghost" onClick={clearFilters}>清除</button>}
        </div>
      )}
      {manualCopyText && (
        <ManualCopyFallback text={manualCopyText} subtitle="已选中事件审计轨迹，可用系统快捷键复制。"
                            ariaLabel="手动复制事件审计轨迹" onClose={() => setManualCopyText('')} />
      )}
      <div className="stream">
        {activeHidden && <EventRow key={`a${activeHidden.seq}`} ev={activeHidden} activeArtifact={activeArtifact} onArtifact={onArtifact} />}
        {windowable && (
          <div className="stream-window-note">
            {shouldWindow
              ? <>为可读性折叠较早 {hiddenCount} 条 · <button className="link-btn" onClick={() => setExpanded(true)}>展开全部</button></>
              : <>已展开全部 {filtered.length} 条 · <button className="link-btn" onClick={() => setExpanded(false)}>收起较早事件</button></>}
          </div>
        )}
        {rendered.length === 0 ? (
          <div className="stream-empty">{filtersActive ? '当前筛选下无匹配事件' : '暂无事件'}</div>
        ) : rendered.map((ev) => <EventRow key={ev.seq} ev={ev} activeArtifact={activeArtifact} onArtifact={onArtifact} />)}
      </div>
    </div>
   </ReasoningModeContext.Provider>
  );
};

export default EventStream;
