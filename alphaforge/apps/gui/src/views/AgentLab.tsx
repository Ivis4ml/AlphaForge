// ReAct 量化研究 Agent · Claude-Desktop 式会话画布。
// 顶部任务输入 → 自主 ReAct 循环（thought/action/observation 逐步展开）→ 每步产出中间产物，
// 最终给主判断与下一步建议。运行中实时回放事件，完成后渲染完整会话与结构化结果。
import React, { useEffect, useMemo, useRef, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getRuns, getReactRun, createReactRun, continueReactRun, getEvents, getConfig } from '../api';
import type {
  RunSummary, ReactRun, ReactStep, ReactDataAudit, ReactFactorTest, ReactStrategy,
  ReactBacktest, ReactRisk, ReactReport, ReactCrossSection, AgentEvent,
} from '../types';
import EventStream from '../components/EventStream';
import LoadingSpinner from '../components/LoadingSpinner';
import CritiqueCard from '../components/CritiqueCard';
import FactorCombo from './artifacts/FactorCombo';
import { Badge, Empty } from '../components/ui';
import { color, font, fmt, fmtSigned, modelShort } from '../theme';
import { baseOption, categoryAxis, valueAxis, tooltipStyle, horizontalBarOption, barChartHeight } from '../chart';

const Codeblock: React.FC<{ lang?: string; children: string }> = ({ lang = 'text', children }) => (
  <div className="codeblock">
    <div className="codeblock-head">
      <span>{lang}</span>
      <span style={{ cursor: 'pointer' }} onClick={() => navigator.clipboard?.writeText(children)} title="复制">⧉</span>
    </div>
    <pre>{children}</pre>
  </div>
);

const Rule: React.FC<{ k: string; v: React.ReactNode }> = ({ k, v }) => (
  <div className="rule-row"><span className="rule-k">{k}</span><span className="rule-v">{v}</span></div>
);

// ---- 结构化结果渲染（每个子代理一种）----
const AuditCard: React.FC<{ a: ReactDataAudit }> = ({ a }) => {
  if (!a?.ok) return <div style={{ fontSize: 13, color: color.bad }}>{a?.note ?? '数据不可用'}</div>;
  return (
    <div>
      <div className="grid grid-4" style={{ marginBottom: 10 }}>
        <Mini label="样本 bar" v={a.n_bars} />
        <Mini label="交易日" v={a.n_days} />
        <Mini label="缺失率" v={a.missing_rate != null ? (a.missing_rate * 100).toFixed(2) + '%' : '—'} />
        <Mini label="放量尖峰" v={a.volume_spike_bars} />
      </div>
      <div style={{ fontSize: 12.5, color: color.textMuted }}>
        字段：{(a.fields ?? []).join(' · ')}　时段：{a.session ? `${a.session[0]}–${a.session[1]}` : '—'}
      </div>
      {a.notes && (
        <ul style={{ margin: '8px 0 0', paddingLeft: 18, color: color.textMuted, fontSize: 12.5, lineHeight: 1.7 }}>
          {a.notes.map((n, i) => <li key={i}>{n}</li>)}
        </ul>
      )}
    </div>
  );
};

const FactorsCard: React.FC<{ list: Array<{ name: string; desc: string; mechanism: string }> }> = ({ list }) => (
  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
    {list.map((f) => (
      <div key={f.name} style={{ display: 'flex', gap: 10, fontSize: 13, alignItems: 'baseline' }}>
        <span className="mono" style={{ color: color.accent, minWidth: 130 }}>{f.name}</span>
        <span style={{ color: color.text }}>{f.desc}</span>
        <span style={{ color: color.textFaint, fontSize: 12 }}>· {f.mechanism}</span>
      </div>
    ))}
  </div>
);

const FactorTestsCard: React.FC<{ tests: ReactFactorTest[]; best: ReactFactorTest | null }> = ({ tests, best }) => {
  const items = tests
    .filter((t) => t.ic != null)
    .map((t) => ({ name: `${t.factor}@${t.horizon}`, value: t.ic, full: `top-bottom ${fmt(t.top_minus_bottom, 5)} · n=${t.n}` }))
    .sort((a, b) => Math.abs(b.value ?? 0) - Math.abs(a.value ?? 0));
  return (
    <div>
      <div style={{ overflowX: 'auto', marginBottom: 12 }}>
        <table className="tbl">
          <thead><tr>{['因子', 'horizon', 'RankIC', 'top-bottom', 'N'].map((h) => <th key={h} style={{ textAlign: 'right' }}>{h}</th>)}</tr></thead>
          <tbody>
            {tests.map((t, i) => {
              const isBest = best && t.factor === best.factor && t.horizon_bars === best.horizon_bars;
              return (
                <tr key={i} style={isBest ? { background: color.accentSoft } : undefined}>
                  <td className="mono" style={{ textAlign: 'right', color: isBest ? color.accent : color.text }}>{t.factor}{isBest ? ' ★' : ''}</td>
                  <td className="mono" style={{ textAlign: 'right', color: color.textMuted }}>{t.horizon}</td>
                  <td className="mono" style={{ textAlign: 'right', color: (t.ic ?? 0) >= 0 ? color.good : color.bad }}>{fmtSigned(t.ic, 4)}</td>
                  <td className="mono" style={{ textAlign: 'right' }}>{fmtSigned(t.top_minus_bottom, 5)}</td>
                  <td className="mono" style={{ textAlign: 'right', color: color.textFaint }}>{t.n}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {items.length > 0 && (
        <ReactECharts
          option={horizontalBarOption({ items, xName: 'RankIC', digits: 4, leftMargin: 150, labelMax: 22 })}
          style={{ height: barChartHeight(items.length, 26) }}
        />
      )}
    </div>
  );
};

const StrategyCard: React.FC<{ s: ReactStrategy }> = ({ s }) => {
  if (s.error) return <div style={{ fontSize: 13, color: color.bad }}>{s.error}</div>;
  const dirLabel = s.direction === 'momentum' ? '动量（顺势）' : '反转（逆势）';
  return (
    <div>
      <div style={{ marginBottom: 8 }}>
        <Badge tone={s.direction === 'momentum' ? 'good' : 'warn'}>{dirLabel}</Badge>
        <span className="mono" style={{ marginLeft: 8, color: color.accent }}>{s.signal_factor}</span>
        <span style={{ marginLeft: 8, color: color.textFaint, fontSize: 12.5 }}>{s.factor_desc}</span>
      </div>
      <Rule k="入场" v={s.entry} />
      <Rule k="方向" v={s.side_rule} />
      <Rule k="持有" v={s.hold} />
      <Rule k="止损" v={s.stop} />
      <Rule k="过滤" v={(s.filters ?? []).join('；')} />
    </div>
  );
};

const BacktestCard: React.FC<{ bt: ReactBacktest }> = ({ bt }) => {
  if (!bt || bt.n_trades === 0) return <div style={{ fontSize: 13, color: color.textMuted }}>{bt?.note ?? '无信号触发'}</div>;
  const pnl = bt.daily_pnl ?? [];
  const pnlOption = baseOption({
    grid: { top: 14, bottom: 40, left: 50, right: 14, containLabel: true },
    tooltip: { trigger: 'axis' as const, ...tooltipStyle,
      formatter: (ps: { dataIndex: number }[]) => { const d = pnl[ps[0]?.dataIndex ?? 0]; return d ? `${d.trade_date}<br/>日盈亏：${fmtSigned((d.pnl) * 100, 3)}%` : ''; } },
    xAxis: categoryAxis(pnl.map((d) => d.trade_date), 40),
    yAxis: valueAxis('日盈亏 (%)'),
    series: [{ type: 'bar' as const, barMaxWidth: 14,
      data: pnl.map((d) => ({ value: +(d.pnl * 100).toFixed(3), itemStyle: { color: d.pnl >= 0 ? color.good : color.bad, borderRadius: [3, 3, 0, 0] } })) }],
  });
  return (
    <div>
      <div className="grid grid-4" style={{ marginBottom: 10 }}>
        <Mini label="交易笔数" v={bt.n_trades} />
        <Mini label="日均笔数" v={bt.trades_per_day} />
        <Mini label="胜率" v={bt.win_rate != null ? (bt.win_rate * 100).toFixed(1) + '%' : '—'} tone="accent" />
        <Mini label="毛均收益" v={fmtSigned(bt.gross_mean_return, 5)} tone={(bt.gross_mean_return ?? 0) >= 0 ? 'good' : 'bad'} />
      </div>
      <div className="grid grid-3" style={{ marginBottom: 12 }}>
        <Mini label="累计收益" v={bt.cum_return != null ? fmtSigned(bt.cum_return * 100, 2) + '%' : '—'} />
        <Mini label="最大回撤" v={bt.max_drawdown != null ? (bt.max_drawdown * 100).toFixed(2) + '%' : '—'} tone="bad" />
        <Mini label="前3日利润占比" v={bt.top3_day_profit_share != null ? (bt.top3_day_profit_share * 100).toFixed(0) + '%' : '—'} />
      </div>
      {bt.fee_stress && (
        <div style={{ marginBottom: 12 }}>
          <div style={{ fontSize: 12.5, color: color.textMuted, marginBottom: 6 }}>手续费压力测试（双边净收益）</div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {bt.fee_stress.map((f) => (
              <div key={f.fee} style={{ background: color.surface2, borderRadius: 10, padding: '8px 12px', minWidth: 110 }}>
                <div style={{ fontSize: 11.5, color: color.textMuted }}>{f.fee_bps}bp</div>
                <div className="mono" style={{ fontSize: 14, fontWeight: 600, color: f.tradable ? color.good : color.bad }}>
                  {fmtSigned(f.net_mean_return, 5)}
                </div>
                <div style={{ fontSize: 10.5, color: f.tradable ? color.good : color.bad }}>{f.tradable ? '可交易' : '不可交易'}</div>
              </div>
            ))}
          </div>
        </div>
      )}
      {pnl.length > 0 && <ReactECharts option={pnlOption} style={{ height: 170 }} />}
      {bt.selection_caveat && (
        <div style={{ marginTop: 10, fontSize: 11.5, color: color.warn, lineHeight: 1.6 }}>⚠ {bt.selection_caveat}</div>
      )}
    </div>
  );
};

const RiskCard: React.FC<{ r: ReactRisk }> = ({ r }) => (
  <div>
    <Badge tone={r.fee_sensitive ? 'warn' : 'good'}>{r.fee_sensitive ? '手续费敏感' : '成本相对可控'}</Badge>
    <ul style={{ margin: '10px 0 0', paddingLeft: 18, color: color.textMuted, fontSize: 13, lineHeight: 1.75 }}>
      {(r.flags ?? []).map((f, i) => <li key={i}>{f}</li>)}
    </ul>
  </div>
);

const CrossSectionCard: React.FC<{ cs: ReactCrossSection }> = ({ cs }) => {
  if (!cs?.available) return <div style={{ fontSize: 13, color: color.textMuted }}>{cs?.note ?? '横截面验证未执行'}</div>;
  const stocks = cs.stocks ?? [];
  return (
    <div>
      <div style={{ marginBottom: 10 }}>
        <Badge tone={cs.robust ? 'good' : 'warn'}>{cs.robust ? '✓ 横截面稳健' : '△ 横截面欠稳健'}</Badge>
        <span style={{ marginLeft: 8, fontSize: 12.5, color: color.textMuted }}>
          因子 {cs.factor}@{cs.horizon} · {cs.n_stocks} 只样本股复算
        </span>
      </div>
      <div className="grid grid-4" style={{ marginBottom: 12 }}>
        <Mini label="均值 IC" v={fmtSigned(cs.mean_ic, 4)} tone={(cs.mean_ic ?? 0) >= 0 ? 'good' : 'bad'} />
        <Mini label="方向一致占比" v={cs.pct_same_sign != null ? (cs.pct_same_sign * 100).toFixed(0) + '%' : '—'} tone="accent" />
        <Mini label="3bp 可交易占比" v={cs.pct_fee_tradable != null ? (cs.pct_fee_tradable * 100).toFixed(0) + '%' : '—'} />
        <Mini label="IC 离散度" v={fmt(cs.ic_dispersion, 4)} />
      </div>
      {stocks.length > 0 && (
        <div style={{ overflowX: 'auto' }}>
          <table className="tbl">
            <thead><tr>{['股票', 'IC', '交易数', '胜率', '3bp 可交易'].map((h) => <th key={h} style={{ textAlign: 'right' }}>{h}</th>)}</tr></thead>
            <tbody>
              {stocks.slice(0, 12).map((s) => (
                <tr key={s.symbol}>
                  <td className="mono" style={{ textAlign: 'right' }}>{s.symbol}</td>
                  <td className="mono" style={{ textAlign: 'right', color: (s.ic ?? 0) >= 0 ? color.good : color.bad }}>{fmtSigned(s.ic, 4)}</td>
                  <td className="mono" style={{ textAlign: 'right', color: color.textMuted }}>{s.n_trades}</td>
                  <td className="mono" style={{ textAlign: 'right' }}>{s.win_rate != null ? (s.win_rate * 100).toFixed(0) + '%' : '—'}</td>
                  <td className="mono" style={{ textAlign: 'right', color: s.fee3_tradable ? color.good : color.textFaint }}>{s.fee3_tradable ? '是' : '否'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};

const ReportCard: React.FC<{ rep: ReactReport }> = ({ rep }) => {
  const c: Record<string, string> = { good: color.good, warn: color.warn, bad: color.bad };
  const cs: Record<string, string> = { good: color.goodSoft, warn: color.warnSoft, bad: color.badSoft };
  const accent = c[rep.verdict_level] ?? color.textMuted;
  return (
    <div>
      <div className="card" style={{ padding: '16px 20px', background: cs[rep.verdict_level] ?? color.surface2, borderLeft: `3px solid ${accent}`, borderTopLeftRadius: 16, borderBottomLeftRadius: 16, marginBottom: 14 }}>
        <div style={{ fontSize: 17, fontWeight: 600, color: accent, lineHeight: 1.4 }}>{rep.verdict}</div>
      </div>
      <div className="grid grid-3">
        <Col title="优点" items={rep.strengths} tone={color.good} />
        <Col title="风险" items={rep.risks} tone={color.bad} />
        <Col title="下一步" items={rep.next_steps} tone={color.accent} />
      </div>
      {rep.critique && (
        <div style={{ marginTop: 14 }}>
          <CritiqueCard critique={rep.critique} title="对抗 critic（独立制衡）" />
        </div>
      )}
    </div>
  );
};

const Col: React.FC<{ title: string; items: string[]; tone: string }> = ({ title, items, tone }) => (
  <div className="card card-pad" style={{ background: color.surface2 }}>
    <div style={{ fontSize: 12.5, fontWeight: 600, color: tone, marginBottom: 8 }}>{title}</div>
    <ul style={{ margin: 0, paddingLeft: 16, color: color.textMuted, fontSize: 12.5, lineHeight: 1.7 }}>
      {items.map((s, i) => <li key={i}>{s}</li>)}
    </ul>
  </div>
);

const Mini: React.FC<{ label: string; v: React.ReactNode; tone?: 'good' | 'bad' | 'accent' }> = ({ label, v, tone }) => {
  const c: Record<string, string> = { good: color.good, bad: color.bad, accent: color.accent };
  return (
    <div style={{ background: color.surface2, borderRadius: 12, padding: '10px 12px' }}>
      <div style={{ fontSize: 12, color: color.textMuted, marginBottom: 4 }}>{label}</div>
      <div className="mono" style={{ fontSize: 18, fontWeight: 600, color: tone ? c[tone] : color.text }}>{v ?? '—'}</div>
    </div>
  );
};

const SECTION_TITLE: Record<string, string> = {
  data_audit: '数据审计', factors: '候选因子', factor_tests: '因子前向 IC 测试',
  strategy: '策略草案', backtest: '回测 · 手续费压力', risk: '风控判断',
  cross_section: '横截面稳健性验证', factor_combo: 'GRPO 组合搜索', report: '主判断与下一步',
};

function renderSection(step: ReactStep, run: ReactRun): React.ReactNode {
  const s = run.sections;
  switch (step.section) {
    case 'data_audit': return s.data_audit ? <AuditCard a={s.data_audit} /> : null;
    case 'factors': return s.factors ? <FactorsCard list={s.factors.factors} /> : null;
    case 'factor_tests': return s.factor_tests ? <FactorTestsCard tests={s.factor_tests.tests} best={s.factor_tests.best} /> : null;
    case 'strategy': return s.strategy ? <StrategyCard s={s.strategy} /> : null;
    case 'backtest': return s.backtest ? <BacktestCard bt={s.backtest} /> : null;
    case 'risk': return s.risk ? <RiskCard r={s.risk} /> : null;
    case 'cross_section': return s.cross_section ? <CrossSectionCard cs={s.cross_section} /> : null;
    case 'factor_combo': return s.factor_combo ? <FactorCombo runId="" data={s.factor_combo} /> : null;
    case 'report': return s.report ? <ReportCard rep={s.report} /> : null;
    default: return null;
  }
}

const AgentLab: React.FC = () => {
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [run, setRun] = useState<ReactRun | null>(null);
  const [loading, setLoading] = useState(true);
  const [symbol, setSymbol] = useState('AAPL');
  const [task, setTask] = useState('研究该股分钟线，判断短周期动量/反转机会，输出可回测、可解释、可风控的日内策略草案');
  const [start, setStart] = useState('2024-09-03');
  const [end, setEnd] = useState('2024-11-29');
  const [useLlm, setUseLlm] = useState(true);
  const [models, setModels] = useState<Array<{ id: string; label: string }>>([
    { id: 'claude-opus-4-8', label: 'Opus 4.8（最强）' },
    { id: 'claude-opus-4-7', label: 'Opus 4.7' },
    { id: 'claude-opus-4-6', label: 'Opus 4.6' },
    { id: 'claude-sonnet-4-6', label: 'Sonnet 4.6（快）' },
  ]);
  const [model, setModel] = useState('claude-opus-4-8');
  const [liveId, setLiveId] = useState('');
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [running, setRunning] = useState(false);
  const [followup, setFollowup] = useState('');
  const lastSeq = useRef(0);

  const reactRuns = useMemo(() => runs.filter((r) => r.kind === 'react'), [runs]);

  useEffect(() => {
    getRuns().then((rs) => {
      setRuns(rs);
      const first = rs.find((r) => r.kind === 'react');
      if (first) getReactRun(first.run_id).then((d) => { setRun(d); setLoading(false); });
      else setLoading(false);
    });
    getConfig().then((c) => {
      if (c?.models?.length) setModels(c.models);
      if (c?.react_default_model) setModel(c.react_default_model);
    });
  }, []);

  // 直播：每次轮询同时取事件流(判完成)与已落盘的 react_run(增量渲染产物卡)
  useEffect(() => {
    if (!liveId || !running) return;
    const timer = setInterval(async () => {
      const [resp, partial] = await Promise.all([getEvents(liveId, 0), getReactRun(liveId)]);
      if (partial && !partial.error) setRun(partial);
      if (resp) {
        setEvents(resp.events);
        if (resp.done) {
          clearInterval(timer);
          const d = await getReactRun(liveId);
          if (d) setRun(d);
          setRunning(false);
          getRuns().then(setRuns);
        }
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [liveId, running]);

  const launch = async () => {
    setEvents([]); lastSeq.current = 0; setRun(null);
    const res = await createReactRun({ symbol, task, start, end, use_llm: useLlm, model });
    if (res?.job_id) { setLiveId(res.job_id); setRunning(true); }
  };

  const pickRun = (id: string) => { setRunning(false); setRun(null); setLoading(true); getReactRun(id).then((d) => { setRun(d); setLoading(false); }); };

  const continueRun = async () => {
    if (!run || !followup.trim()) return;
    const res = await continueReactRun({ run_id: run.run_id, instruction: followup.trim(), use_llm: useLlm, model });
    if (res?.run_id) { setEvents([]); lastSeq.current = 0; setRunning(true); setLiveId(res.run_id); setFollowup(''); }
  };

  return (
    <div className="lab">
      {/* 任务输入 */}
      <div className="lab-composer">
        <div style={{ fontSize: 13, color: color.textMuted, marginBottom: 8 }}>研究任务</div>
        <textarea className="input" rows={2} value={task} onChange={(e) => setTask(e.target.value)} style={{ resize: 'vertical', marginBottom: 10 }} />
        <div className="lab-row">
          <label style={{ fontSize: 12, color: color.textMuted }}>标的 <input className="input" style={{ width: 100 }} value={symbol} onChange={(e) => setSymbol(e.target.value)} /></label>
          <label style={{ fontSize: 12, color: color.textMuted }}>起 <input className="input" style={{ width: 120 }} value={start} onChange={(e) => setStart(e.target.value)} /></label>
          <label style={{ fontSize: 12, color: color.textMuted }}>止 <input className="input" style={{ width: 120 }} value={end} onChange={(e) => setEnd(e.target.value)} /></label>
          <label style={{ fontSize: 12.5, display: 'flex', gap: 6, alignItems: 'center' }}>
            <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} /> LLM 调度
          </label>
          {useLlm && (
            <select className="input" style={{ width: 'auto', padding: '6px 10px' }} value={model} onChange={(e) => setModel(e.target.value)} title="claude -p 模型">
              {models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
            </select>
          )}
          <button className="btn" onClick={launch} disabled={running}>{running ? '运行中…' : '▸ 运行研究'}</button>
          {reactRuns.length > 0 && (
            <select className="input" style={{ width: 'auto', marginLeft: 'auto' }} value={run?.run_id ?? ''} onChange={(e) => pickRun(e.target.value)}>
              <option value="" disabled>历史运行…</option>
              {reactRuns.map((r) => <option key={r.run_id} value={r.run_id}>{r.symbol ?? r.run_id} · {r.created?.slice(5, 16)}</option>)}
            </select>
          )}
        </div>
      </div>

      {/* 直播：运行中即增量渲染产物卡；尚无步骤时退回事件流/加载 */}
      {running && (
        <div style={{ marginBottom: 18 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
            <span className="live-dot" />
            <span style={{ fontWeight: 600 }}>ReAct 循环运行中…产物将随步骤逐个出现</span>
          </div>
          {run && (run.steps?.length ?? 0) > 0
            ? <Conversation run={run} live />
            : (events.length > 0 ? <EventStream events={events} visible={events.length} /> : <LoadingSpinner label="启动引擎…" />)}
        </div>
      )}

      {/* 会话主体 */}
      {!running && loading && <LoadingSpinner label="载入研究会话…" />}
      {!running && !loading && !run && <Empty msg="还没有 ReAct 研究运行。在上方输入任务并点击「运行研究」。" />}
      {!running && run && !run.error && <Conversation run={run} />}
      {!running && run?.error && <Empty msg={run.error} />}

      {/* 追问 / 干预：在任意已完成运行上插入指令并继续循环 */}
      {!running && run && !run.error && (
        <div className="lab-followup">
          <input
            className="input"
            placeholder="追问 / 干预：如『改用反转方向、z 阈值提到 1.5』『换 30 分钟 horizon 重测』『再做横截面验证』…"
            value={followup}
            onChange={(e) => setFollowup(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); continueRun(); } }}
          />
          <button className="btn" onClick={continueRun} disabled={!followup.trim()}>追问</button>
        </div>
      )}
    </div>
  );
};

const SECTION_ORDER = ['data_audit', 'factors', 'factor_tests', 'strategy', 'backtest', 'cross_section', 'factor_combo', 'risk', 'report'];

const Conversation: React.FC<{ run: ReactRun; live?: boolean }> = ({ run, live }) => {
  // 成果速览：每类产物取最新一步，做成可跳转锚点
  const sectionStep: Record<string, number> = {};
  run.steps.forEach((s) => { if (s.section && s.section !== 'none') sectionStep[s.section] = s.i; });
  const chips = SECTION_ORDER.filter((k) => k in sectionStep);
  const jump = (k: string) => {
    const el = document.getElementById(`sec-step-${sectionStep[k]}`);
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };
  return (
    <div>
      {/* 任务头 */}
      <div style={{ marginBottom: 6 }}>
        <div style={{ fontSize: 22, fontWeight: 700, letterSpacing: '-0.02em' }}>{run.symbol} · 日内研究</div>
        <div style={{ fontSize: 13.5, color: color.textMuted, marginTop: 4, lineHeight: 1.6 }}>{run.task}</div>
        <div style={{ display: 'flex', gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
          <Badge tone="neutral">{run.range?.[0]} ~ {run.range?.[1]}</Badge>
          <Badge tone="neutral">{run.resolution}</Badge>
          <Badge tone={run.used_llm ? 'accent' : 'neutral'}>{run.used_llm ? `LLM 调度 · ${modelShort(run.model)}` : '离线确定性'}</Badge>
          {run.report && <Badge tone={run.report.verdict_level === 'good' ? 'good' : run.report.verdict_level === 'bad' ? 'bad' : 'warn'}>{run.report.verdict_level === 'good' ? '✓ 可推进' : run.report.verdict_level === 'bad' ? '✕ 不推进' : '△ 有保留'}</Badge>}
        </div>
      </div>

      {/* 成果速览（产物锚点） */}
      {chips.length > 0 && (
        <div className="artifact-strip">
          <span className="artifact-strip-label">成果 Artifacts</span>
          {chips.map((k) => <button key={k} className="stage-chip" onClick={() => jump(k)}>{SECTION_TITLE[k]}</button>)}
        </div>
      )}

      {/* 逐步会话 */}
      {run.steps.map((step) => (
        step.action === 'user_note' ? (
          <div key={step.i} className="user-turn">
            <div className="user-bubble"><span style={{ opacity: 0.7, marginRight: 6 }}>追问</span>{step.thought}</div>
          </div>
        ) : (
          <div key={step.i} className="step" id={`sec-step-${step.i}`}>
            <div className="step-head">
              <span className="step-idx">Step {step.i}</span>
              <span className="agent-badge">{step.agent}</span>
              <span className="method-chip">{step.action}</span>
            </div>
            {step.thought && <div className="step-thought">{step.thought}</div>}
            <Codeblock lang={`${step.agent} · observation`}>{`[${step.agent}] ${step.action}\n${step.observation}`}</Codeblock>
            {(() => {
              const node = renderSection(step, run);
              return node ? (
                <div className="section-card">
                  <div className="section-card-h">{SECTION_TITLE[step.section] ?? '结果'}</div>
                  {node}
                </div>
              ) : null;
            })()}
          </div>
        )
      ))}

      {live ? (
        <div className="step">
          <div className="step-head">
            <span className="working-dot" />
            <span className="swarm-lane-title">智能体工作中…</span>
          </div>
          <div className="working-bar" style={{ margin: '8px 0' }} />
          <div className="shimmer" style={{ height: 56, marginTop: 6 }} />
        </div>
      ) : (
        <div style={{ fontSize: 11.5, color: color.textFaint, lineHeight: 1.6, marginTop: 18 }}>⚠ {run.caveat}</div>
      )}
    </div>
  );
};

export default AgentLab;
