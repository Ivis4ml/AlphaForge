// Advisor 交叉评审（Round 11，参考任务-C 的产品内评审）：把确定性评审产物做成可交互、可筛选、可导出的视图。
// 头条裁决 + 过程自审(Process Audit) + Evidence Map(发现映射回证据来源) + 六位 advisor 泳道 + 阻断项 + 清单/行动 +
// 复制备忘录(失败手动兜底) + 可选 LLM 深化叙事。所有数据来自 advisor_review 产物，不在前端造数。
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { getAdvisorReview, deepenAdvisor } from '../../api';
import { writeClipboard } from '../../clipboard';
import type {
  AdvisorBlock, AdvisorFinding, AdvisorProcessAudit, AdvisorReview as AdvisorReviewData,
  AdvisorSeverity, AdvisorVerdict,
} from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import ManualCopyFallback from '../../components/ManualCopyFallback';
import { Badge, Card, Empty } from '../../components/ui';
import { color } from '../../theme';

const VERDICT_LABEL: Record<AdvisorVerdict, string> = { pass: '通过', watch: '观察', fail: '阻断' };
const VERDICT_TONE: Record<AdvisorVerdict, 'good' | 'warn' | 'bad'> = { pass: 'good', watch: 'warn', fail: 'bad' };
const SEVERITY_TONE: Record<string, 'neutral' | 'warn' | 'bad'> = { low: 'neutral', medium: 'warn', high: 'bad' };

type VerdictFilter = 'all' | AdvisorVerdict;
type SeverityFilter = 'all' | 'issue' | AdvisorSeverity;
type EvidenceFilter = 'all' | string;
type EvidenceRow = { ref: string; findings: number; checklist: number; blockers: number; high: number; medium: number; low: number };

const VERDICT_FILTERS: Array<{ value: VerdictFilter; label: string }> = [
  { value: 'all', label: '全部结论' }, { value: 'fail', label: '阻断' },
  { value: 'watch', label: '观察' }, { value: 'pass', label: '通过' },
];
const SEVERITY_FILTERS: Array<{ value: SeverityFilter; label: string }> = [
  { value: 'all', label: '全部严重度' }, { value: 'issue', label: '中高优先级' },
  { value: 'high', label: 'High' }, { value: 'medium', label: 'Medium' }, { value: 'low', label: 'Low' },
];

function matchSeverity(f: AdvisorFinding, s: SeverityFilter): boolean {
  if (s === 'all') return true;
  if (s === 'issue') return f.severity === 'high' || f.severity === 'medium';
  return f.severity === s;
}
function matchEvidence(evidence: string | undefined, ref: EvidenceFilter): boolean {
  if (ref === 'all') return true;
  return Boolean(evidence?.toLowerCase().includes(ref.toLowerCase()));
}
function matchFinding(f: AdvisorFinding, s: SeverityFilter, e: EvidenceFilter): boolean {
  return matchSeverity(f, s) && matchEvidence(f.evidence, e);
}

function buildEvidenceIndex(data: AdvisorReviewData): EvidenceRow[] {
  const findings = data.advisors.flatMap((a) => a.findings);
  const refs = data.evidence_refs.length ? data.evidence_refs : Array.from(new Set(findings.map((f) => f.evidence.split(/[.\s:=]/)[0]).filter(Boolean)));
  return refs.map((ref) => {
    const mf = findings.filter((f) => matchEvidence(f.evidence, ref));
    return {
      ref,
      findings: mf.length,
      checklist: data.checklist.filter((c) => matchEvidence(c.evidence, ref)).length,
      blockers: data.overall.blocking_issues.filter((f) => matchEvidence(f.evidence, ref)).length,
      high: mf.filter((f) => f.severity === 'high').length,
      medium: mf.filter((f) => f.severity === 'medium').length,
      low: mf.filter((f) => f.severity === 'low').length,
    };
  });
}

function bestRefFor(evidence: string | undefined, rows: EvidenceRow[]): string | null {
  if (!evidence) return null;
  const matched = rows.map((r) => r.ref).filter((r) => matchEvidence(evidence, r)).sort((a, b) => b.length - a.length);
  return matched[0] ?? null;
}

function fmtSeconds(s: number | undefined): string {
  if (s == null || !Number.isFinite(s)) return '—';
  const v = Math.max(0, Math.round(s));
  if (v < 60) return `${v}s`;
  const m = Math.floor(v / 60), rest = v % 60;
  if (m < 60) return rest ? `${m}m ${rest}s` : `${m}m`;
  const h = Math.floor(m / 60), mm = m % 60;
  return mm ? `${h}h ${mm}m` : `${h}h`;
}

function findingLine(f: AdvisorFinding, i: number): string {
  return [`${i + 1}. [${f.severity}] ${f.title}`, `   细节: ${f.detail}`, `   证据: ${f.evidence}`, `   行动: ${f.action}`].join('\n');
}
function reviewMemo(data: AdvisorReviewData): string {
  const o = data.overall;
  const blockers = o.blocking_issues?.length ? o.blocking_issues.map(findingLine).join('\n') : '无 high severity 阻断项。';
  const advisors = data.advisors.map((a) => [
    `## ${a.name} · ${VERDICT_LABEL[a.verdict]} · ${a.score}/100`, a.role, a.summary,
    a.findings.length ? a.findings.map(findingLine).join('\n') : '无主要问题。',
  ].join('\n')).join('\n\n');
  const checklist = data.checklist.map((c, i) => `${i + 1}. [${VERDICT_LABEL[c.status]}] ${c.item} — ${c.evidence}`).join('\n');
  const actions = data.next_actions.length ? data.next_actions.map((a, i) => `${i + 1}. ${a}`).join('\n') : '当前无中高优先级行动项。';
  const pa = data.process_audit;
  const paLine = pa ? `${VERDICT_LABEL[pa.status]} · ${pa.summary}` : '本次评审未声明过程自审。';
  return [
    '# Advisor 交叉评审备忘录', `生成时间: ${data.generated_at}`, `方法: ${data.method}`, '',
    `总体: ${VERDICT_LABEL[o.verdict]} · ${o.score}/100`, o.summary, '',
    '## 阻断项', blockers, '', '## 过程自审', paLine, '', advisors, '',
    '## 清单', checklist, '', '## 优先行动', actions, '',
    '## 证据来源', data.evidence_refs.join(', ') || '—', '', `Caveat: ${data.caveat}`,
  ].join('\n');
}

const EvidenceAnchor: React.FC<{ evidence: string; rows: EvidenceRow[]; onSelect: (r: EvidenceFilter) => void }> = ({ evidence, rows, onSelect }) => {
  const ref = bestRefFor(evidence, rows);
  if (!ref) return <code className="mono">{evidence}</code>;
  return <button className="advisor-evidence-anchor mono" type="button" onClick={() => onSelect(ref)} title={`聚焦证据 ${ref}`}>{evidence}</button>;
};

const Finding: React.FC<{ finding: AdvisorFinding; rows: EvidenceRow[]; onEvidence: (r: EvidenceFilter) => void }> = ({ finding, rows, onEvidence }) => (
  <div className={`advisor-finding severity-${finding.severity}`}>
    <div className="advisor-finding-head">
      <Badge tone={SEVERITY_TONE[finding.severity] ?? 'neutral'}>{finding.severity}</Badge>
      <span>{finding.title}</span>
    </div>
    <div className="advisor-finding-detail">{finding.detail}</div>
    <div className="advisor-evidence"><span>证据</span><EvidenceAnchor evidence={finding.evidence} rows={rows} onSelect={onEvidence} /></div>
    <div className="advisor-action">{finding.action}</div>
  </div>
);

const ProcessAuditPanel: React.FC<{ audit?: AdvisorProcessAudit }> = ({ audit }) => {
  if (!audit) return null;
  const t = audit.totals ?? {};
  const th = audit.thresholds ?? {};
  const rows = [
    { label: '事件', value: t.total_events, hint: th.min_events != null ? `≥${th.min_events}` : undefined },
    { label: '推理块', value: t.reasoning_blocks, hint: th.min_reasoning_blocks != null ? `≥${th.min_reasoning_blocks}` : undefined },
    { label: '推理细节', value: t.reasoning_details },
    { label: '产物锚点', value: t.artifact_events, hint: th.min_artifact_events != null ? `≥${th.min_artifact_events}` : undefined },
    { label: '进度心跳', value: t.progress_events },
    { label: '阶段', value: t.phase_count },
    { label: 'warn', value: t.warn_events },
    { label: 'bad', value: t.bad_events },
    { label: '最长静默', value: fmtSeconds(t.max_gap_seconds as number | undefined), hint: th.max_gap_warn_seconds ? `>${th.max_gap_warn_seconds}s 预警` : undefined },
    { label: '时长', value: fmtSeconds(t.duration_seconds as number | undefined) },
    { label: '长间隔次数', value: t.long_gap_events },
  ];
  return (
    <Card title="过程自审 · Agent Traceability" hint="审计本次运行自己的事件流" style={{ marginBottom: 16 }}>
      <div className={`process-audit verdict-${audit.status}`}>
        <div className="process-audit-head">
          <div className="process-audit-summary">{audit.summary}</div>
          <Badge tone={VERDICT_TONE[audit.status]}>{VERDICT_LABEL[audit.status]}</Badge>
        </div>
        <div className="process-audit-grid">
          {rows.map((r) => (
            <div key={r.label} className="process-audit-stat">
              <span>{r.label}</span><b>{r.value ?? '—'}</b>{r.hint && <small>{r.hint}</small>}
            </div>
          ))}
        </div>
      </div>
    </Card>
  );
};

const EvidenceMap: React.FC<{ rows: EvidenceRow[]; active: EvidenceFilter; onSelect: (r: EvidenceFilter) => void }> = ({ rows, active, onSelect }) => {
  if (rows.length === 0) return <Empty msg="该评审没有声明证据引用" />;
  return (
    <div className="advisor-evidence-map">
      {rows.map((row) => (
        <button key={row.ref} className={`advisor-evidence-node ${active === row.ref ? 'active' : ''}`} type="button"
                aria-pressed={active === row.ref} onClick={() => onSelect(active === row.ref ? 'all' : row.ref)}>
          <span className="advisor-evidence-ref mono">{row.ref}</span>
          <span className="advisor-evidence-counts">
            <b>{row.findings}</b> findings <b>{row.checklist}</b> checks
            {row.blockers > 0 && <b className="bad">{row.blockers} 阻断</b>}
          </span>
          <span className="advisor-evidence-severity">
            <span className={row.high > 0 ? 'bad' : ''}>H{row.high}</span>
            <span className={row.medium > 0 ? 'warn' : ''}>M{row.medium}</span>
            <span>L{row.low}</span>
          </span>
        </button>
      ))}
    </div>
  );
};

const AdvisorReview: React.FC<{ runId: string }> = ({ runId }) => {
  const [data, setData] = useState<AdvisorReviewData | null>(null);
  const [loading, setLoading] = useState(true);
  const [verdictFilter, setVerdictFilter] = useState<VerdictFilter>('all');
  const [severityFilter, setSeverityFilter] = useState<SeverityFilter>('all');
  const [evidenceFilter, setEvidenceFilter] = useState<EvidenceFilter>('all');
  const [copyState, setCopyState] = useState<'idle' | 'ok' | 'failed'>('idle');
  const [manualCopyText, setManualCopyText] = useState('');
  const [deepen, setDeepen] = useState<{ source: string; narrative: string } | null>(null);
  const [deepening, setDeepening] = useState(false);
  const runIdRef = useRef(runId);

  useEffect(() => {
    runIdRef.current = runId;
    let alive = true;
    setLoading(true); setCopyState('idle'); setManualCopyText(''); setDeepen(null); setDeepening(false);
    setVerdictFilter('all'); setSeverityFilter('all'); setEvidenceFilter('all');
    getAdvisorReview(runId).then((d) => {
      if (!alive) return;   // 切换运行后丢弃过期响应，避免旧 run 数据盖到新 run
      setData(d && !d.error ? d : null); setLoading(false);
    });
    return () => { alive = false; };
  }, [runId]);

  useEffect(() => {
    if (copyState === 'idle') return undefined;
    const t = window.setTimeout(() => setCopyState('idle'), 1400);
    return () => window.clearTimeout(t);
  }, [copyState]);

  const evidenceIndex = useMemo(() => (data ? buildEvidenceIndex(data) : []), [data]);

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (!data) return <div className="artifact-pane"><Empty msg="该运行无 Advisor 交叉评审数据" /></div>;

  const o = data.overall;
  const all = data.advisors.flatMap((a) => a.findings);
  const highCount = all.filter((f) => f.severity === 'high').length;
  const mediumCount = all.filter((f) => f.severity === 'medium').length;
  const lowCount = all.filter((f) => f.severity === 'low').length;
  const sevActive = severityFilter !== 'all';
  const evActive = evidenceFilter !== 'all';
  const filtersActive = sevActive || verdictFilter !== 'all' || evActive;
  const filteredBlockers = o.blocking_issues.filter((f) => matchFinding(f, severityFilter, evidenceFilter));
  const filteredAdvisors = data.advisors.filter((a) => {
    if (verdictFilter !== 'all' && a.verdict !== verdictFilter) return false;
    if ((sevActive || evActive) && !a.findings.some((f) => matchFinding(f, severityFilter, evidenceFilter))) return false;
    return true;
  });
  const filteredChecklist = data.checklist.filter((c) =>
    (verdictFilter === 'all' || c.status === verdictFilter) && matchEvidence(c.evidence, evidenceFilter));
  const findingsFor = (a: AdvisorBlock) => a.findings.filter((f) => matchFinding(f, severityFilter, evidenceFilter));
  const clearFilters = () => { setVerdictFilter('all'); setSeverityFilter('all'); setEvidenceFilter('all'); };

  const copyMemo = async () => {
    const memo = reviewMemo(data);
    const ok = await writeClipboard(memo);
    setCopyState(ok ? 'ok' : 'failed');
    setManualCopyText(ok ? '' : memo);
  };
  const runDeepen = async () => {
    const rid = runId;
    setDeepening(true);
    const res = await deepenAdvisor(rid);
    if (runIdRef.current !== rid) return;   // 深化耗时较长，切换运行后丢弃过期叙事
    setDeepen(res || { source: 'error', narrative: '深化失败，请稍后重试。' });
    setDeepening(false);
  };

  return (
    <div className="artifact-pane">
      {/* 头条裁决 */}
      <div className={`advisor-hero verdict-${o.verdict}`}>
        <div className="advisor-hero-main">
          <div className="advisor-kicker">ADVISOR CROSS REVIEW · 交叉评审</div>
          <div className="advisor-title">交叉评审：{VERDICT_LABEL[o.verdict]}</div>
          <div className="advisor-summary">{o.summary}</div>
        </div>
        <div className="advisor-score"><span>{o.score}</span><small>/100</small></div>
        <div className="advisor-hero-actions">
          <button className={`btn-ghost ${copyState !== 'idle' ? copyState : ''}`} type="button" onClick={copyMemo}
                  title="复制完整评审备忘录">
            {copyState === 'ok' ? '已复制' : copyState === 'failed' ? '失败' : '复制备忘录'}
          </button>
          <button className="btn-ghost" type="button" onClick={runDeepen} disabled={deepening} title="用 LLM 把评审压成一段叙事（可选，不改评分）">
            {deepening ? '深化中…' : 'LLM 深化'}
          </button>
        </div>
      </div>

      {manualCopyText && (
        <ManualCopyFallback text={manualCopyText} subtitle="已选中完整评审备忘录，可用系统快捷键复制。"
                            ariaLabel="手动复制评审备忘录" onClose={() => setManualCopyText('')} />
      )}

      {deepen && (
        <div className={`advisor-deepen ${deepen.source === 'error' ? 'err' : ''}`}>
          <div className="advisor-deepen-head">
            <span>LLM 深化叙事</span>
            <span className="hint">{deepen.source === 'llm' ? 'LLM 生成' : deepen.source === 'deterministic' ? 'LLM 不可用 · 确定性回退' : '失败'}</span>
          </div>
          <div className="advisor-deepen-body">{deepen.narrative}</div>
        </div>
      )}

      {/* 筛选条 */}
      <div className="advisor-toolbar" role="search" aria-label="评审筛选">
        <div className="advisor-stat-strip">
          <span><b>{data.advisors.length}</b> advisors</span>
          <span className={highCount ? 'bad' : ''}><b>{highCount}</b> high</span>
          <span className={mediumCount ? 'warn' : ''}><b>{mediumCount}</b> medium</span>
          <span><b>{lowCount}</b> low</span>
        </div>
        <select className="input advisor-filter-select" value={verdictFilter} onChange={(e) => setVerdictFilter(e.target.value as VerdictFilter)} aria-label="结论">
          {VERDICT_FILTERS.map((x) => <option key={x.value} value={x.value}>{x.label}</option>)}
        </select>
        <select className="input advisor-filter-select" value={severityFilter} onChange={(e) => setSeverityFilter(e.target.value as SeverityFilter)} aria-label="严重度">
          {SEVERITY_FILTERS.map((x) => <option key={x.value} value={x.value}>{x.label}</option>)}
        </select>
        <select className="input advisor-filter-select" value={evidenceFilter} onChange={(e) => setEvidenceFilter(e.target.value as EvidenceFilter)} aria-label="证据来源">
          <option value="all">全部证据</option>
          {evidenceIndex.map((r) => <option key={r.ref} value={r.ref}>{r.ref}</option>)}
        </select>
        {filtersActive && <button className="btn-ghost" type="button" onClick={clearFilters}>清除筛选</button>}
      </div>

      {/* 清单 · Checklist：紧随筛选条置顶，定高滚动选择（不再全部铺开），点击行聚焦其证据来源 */}
      <Card title="清单 · Checklist" hint={`${filteredChecklist.length} / ${data.checklist.length} · 可滚动 · 点击聚焦证据`} style={{ marginBottom: 16 }}>
        {filteredChecklist.length > 0 ? (
          <div className="advisor-checklist" role="listbox" aria-label="评审清单">
            {filteredChecklist.map((c) => {
              const ref = bestRefFor(c.evidence, evidenceIndex);
              const active = !!ref && evidenceFilter === ref;
              return (
                <button key={c.item} type="button" role="option" aria-selected={active}
                        className={`advisor-check-item status-${c.status} ${active ? 'active' : ''}`}
                        onClick={() => ref && setEvidenceFilter(active ? 'all' : ref)}
                        title={ref ? `聚焦证据 ${ref}` : c.evidence}>
                  <Badge tone={VERDICT_TONE[c.status]}>{VERDICT_LABEL[c.status]}</Badge>
                  <span className="advisor-check-body">
                    <span className="advisor-check-item-title">{c.item}</span>
                    <span className="advisor-check-item-ev mono">{c.evidence}</span>
                  </span>
                </button>
              );
            })}
          </div>
        ) : <Empty msg="当前筛选下没有清单项" />}
      </Card>

      <ProcessAuditPanel audit={data.process_audit} />

      <Card title="Evidence Map · 证据地图" hint={evActive ? `聚焦 ${evidenceFilter}` : `${evidenceIndex.length} 个证据来源`} style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12, color: color.textFaint, marginBottom: 10, lineHeight: 1.6 }}>
          每块=一个产物来源；findings/checks 为映射到该来源的发现/检查条数，H/M/L 为严重度。点击聚焦，与下方联动筛选。
        </div>
        <EvidenceMap rows={evidenceIndex} active={evidenceFilter} onSelect={setEvidenceFilter} />
      </Card>

      {o.blocking_issues?.length > 0 && (
        <Card title="阻断项" hint="high severity" style={{ marginBottom: 16 }}>
          {filteredBlockers.length > 0 ? (
            <div className="advisor-findings">
              {filteredBlockers.map((f, i) => <Finding key={`${f.title}-${i}`} finding={f} rows={evidenceIndex} onEvidence={setEvidenceFilter} />)}
            </div>
          ) : <Empty msg="当前筛选下没有阻断项" />}
        </Card>
      )}

      <Card title="Reviewer Lanes · 六位 advisor" hint={`${filteredAdvisors.length} / ${data.advisors.length}`} style={{ marginBottom: 16 }}>
        {filteredAdvisors.length > 0 ? (
          <div className="advisor-grid">
            {filteredAdvisors.map((a) => {
              const fs = findingsFor(a);
              return (
                <div key={a.id} className="advisor-card">
                  <div className="advisor-card-head">
                    <div><div className="advisor-name">{a.name}</div><div className="advisor-role">{a.role}</div></div>
                    <Badge tone={VERDICT_TONE[a.verdict]}>{VERDICT_LABEL[a.verdict]}</Badge>
                  </div>
                  <div className={`advisor-meter verdict-${a.verdict}`} aria-label={`${a.name} 得分 ${a.score}`}>
                    <div style={{ width: `${Math.max(0, Math.min(100, a.score))}%` }} />
                  </div>
                  <div className="advisor-card-summary">{a.summary}</div>
                  {fs.length > 0 ? (
                    <div className="advisor-mini-findings">
                      {fs.map((f, i) => <Finding key={`${a.id}-${i}`} finding={f} rows={evidenceIndex} onEvidence={setEvidenceFilter} />)}
                    </div>
                  ) : <div className="advisor-ok">未发现该维度的主要问题。</div>}
                </div>
              );
            })}
          </div>
        ) : <Empty msg="当前筛选下没有匹配的 advisor" />}
      </Card>

      <Card title="优先行动 · Next Actions" hint="按优先级" style={{ marginBottom: 16 }}>
        {data.next_actions.length > 0 ? (
          <ol className="advisor-actions">{data.next_actions.map((a) => <li key={a}>{a}</li>)}</ol>
        ) : <Empty msg="当前无中高优先级行动项" />}
        <div className="advisor-refs">{data.evidence_refs.map((r) => <span key={r} className="mono">{r}</span>)}</div>
      </Card>

      <div style={{ fontSize: 11.5, color: color.textFaint, lineHeight: 1.6, padding: '12px 4px 0' }}>{data.caveat}</div>
    </div>
  );
};

export default AdvisorReview;
