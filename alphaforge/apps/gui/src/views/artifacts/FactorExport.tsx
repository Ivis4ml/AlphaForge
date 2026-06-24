// 因子产出（对外交付）：把本次运行找到的因子（单因子 + GRPO/MCTS 组合）整理成可记录、可解释、可执行、
// 可对接的交付。每张卡=身份/机制/公式/指标 + 一段忠实可运行的 Python；顶部可下载自包含模块与对接 manifest；
// 末尾给 Agentic 接入清单与示例。所有数据来自 factor_export 产物，不在前端造数。
import React, { useEffect, useState } from 'react';
import { getFactorExport } from '../../api';
import { writeClipboard } from '../../clipboard';
import type { FactorExport as FactorExportData, FactorExportCard } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, Badge, Segmented } from '../../components/ui';
import { color, fmt } from '../../theme';

type Lang = 'python' | 'rust';
const PY_KW = new Set('def return import from as if else elif for while in not and or None True False lambda with try except class is pass raise assert yield global del async await'.split(' '));
const RS_KW = new Set('fn let pub use mut match if else for while in return struct enum impl trait self Self as crate mod where move ref dyn const static true false None Some Ok Err PolarsResult Vec Expr DataFrame Series f64 i64 usize'.split(' '));

// 轻量语法高亮（无第三方依赖）：分词出注释/字符串/数字/关键字，其余按默认色。够用于展示生成代码。
function highlight(code: string, lang: Lang): React.ReactNode[] {
  const kw = lang === 'rust' ? RS_KW : PY_KW;
  const cmt = lang === 'rust' ? '\\/\\/[^\\n]*' : '#[^\\n]*';
  const re = new RegExp(`(${cmt})|("(?:[^"\\\\]|\\\\.)*"|'(?:[^'\\\\]|\\\\.)*')|(\\b\\d[\\d_.eE]*\\b)|([A-Za-z_][A-Za-z0-9_]*)`, 'g');
  const out: React.ReactNode[] = [];
  let last = 0; let m: RegExpExecArray | null; let i = 0;
  const push = (t: string, c?: string) => out.push(c ? <span key={i++} style={{ color: c }}>{t}</span> : <span key={i++}>{t}</span>);
  while ((m = re.exec(code)) !== null) {
    if (m.index > last) push(code.slice(last, m.index));
    if (m[1]) push(m[1], color.textFaint);
    else if (m[2]) push(m[2], color.good);
    else if (m[3]) push(m[3], color.accent);
    else if (m[4]) push(m[4], kw.has(m[4]) ? color.warn : undefined);
    last = re.lastIndex;
  }
  if (last < code.length) push(code.slice(last));
  return out;
}

function download(filename: string, text: string, mime = 'text/plain;charset=utf-8'): boolean {
  try {
    const blob = new Blob([text], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click(); document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    return true;
  } catch { return false; }
}

const CopyBtn: React.FC<{ text: string; label?: string }> = ({ text, label = '复制' }) => {
  const [state, setState] = useState<'idle' | 'ok' | 'fail'>('idle');
  useEffect(() => { if (state === 'idle') return; const t = window.setTimeout(() => setState('idle'), 1400); return () => window.clearTimeout(t); }, [state]);
  return (
    <button className="btn-ghost" type="button" style={{ fontSize: 11.5 }}
            onClick={async () => setState((await writeClipboard(text)) ? 'ok' : 'fail')}>
      {state === 'ok' ? '已复制' : state === 'fail' ? '复制失败' : label}
    </button>
  );
};

const CodeBlock: React.FC<{ code: string; lang: Lang; defaultOpen?: boolean; toggleLabel?: string }> = ({ code, lang, defaultOpen = false, toggleLabel }) => {
  const [open, setOpen] = useState(defaultOpen);
  const label = toggleLabel ?? (lang === 'rust' ? '参考 Rust(polars)' : '可执行 Python');
  return (
    <div style={{ marginTop: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <button className="btn-ghost" type="button" style={{ fontSize: 11.5 }} onClick={() => setOpen((v) => !v)} aria-expanded={open}>
          {open ? '⊖ 收起代码' : `⊞ ${label}`}
        </button>
        {open && <CopyBtn text={code} />}
      </div>
      {open && (
        <pre style={{ marginTop: 6, padding: '10px 12px', background: color.bg, border: `0.5px solid ${color.border}`,
                      borderRadius: 9, overflowX: 'auto', fontSize: 11.5, lineHeight: 1.55, maxHeight: 360 }}>
          <code className="mono" style={{ whiteSpace: 'pre' }}>{highlight(code, lang)}</code>
        </pre>
      )}
    </div>
  );
};

const Metric: React.FC<{ k: string; v: number | null | undefined; good?: boolean }> = ({ k, v, good }) => (
  <span className="metric-chip" style={{ fontSize: 11 }}>
    <span className="mk">{k}</span>
    <span className="mv" style={good != null ? { color: good ? color.good : color.textMuted } : undefined}>{v == null ? '—' : fmt(v, Math.abs(v) < 1 ? 4 : 2)}</span>
  </span>
);

const sourceTone = (s: string): 'accent' | 'warn' | 'neutral' => (s === 'MCTS' ? 'warn' : s === 'GRPO' ? 'accent' : 'neutral');

const FactorCardView: React.FC<{ c: FactorExportCard; lang: Lang }> = ({ c, lang }) => {
  const m = c.metrics || {};
  const dir = c.direction != null ? (c.direction >= 0 ? '+1 取高分位' : '−1 取低分位') : null;
  const code = lang === 'rust'
    ? (c.rust_code || '// 该因子暂无 Rust 参考移植（含本移植器未覆盖的构造）；请参考 Python 权威实现。')
    : c.python_code + (c.usage ? `\n\n# 用法\n${c.usage}` : '');
  return (
    <div className="card card-pad" style={{ marginBottom: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
        <span className="mono" style={{ fontSize: 13.5, fontWeight: 700, color: color.text, wordBreak: 'break-word' }}>{c.name}</span>
        <Badge tone={sourceTone(c.source)}>{c.source === 'single' ? '单因子' : `${c.source} 组合`}</Badge>
        {c.op && c.op !== 'linear' && <Badge tone="neutral">{c.op}</Badge>}
        {c.gated && <Badge tone="good">过门控</Badge>}
        {c.category && <span style={{ fontSize: 11, color: color.textFaint }}>{c.category}</span>}
      </div>
      <div style={{ fontSize: 12.5, color: color.textMuted, lineHeight: 1.6, marginBottom: 6 }}>{c.mechanism}</div>
      {c.formula && (
        <div className="mono" style={{ fontSize: 11.5, color: color.textFaint, marginBottom: 6, wordBreak: 'break-word' }}>◆ {c.formula}
          {dir && <span style={{ marginLeft: 10 }}>方向 {dir}</span>}
          {c.lookback != null && <span style={{ marginLeft: 10 }}>回看 {c.lookback} bars</span>}
        </div>
      )}
      {c.kind === 'combo' && c.factors && (
        <div className="mono" style={{ fontSize: 11.5, color: color.textFaint, marginBottom: 6, wordBreak: 'break-word' }}>
          ◆ <span style={{ color: color.textMuted }}>按 {c.op || 'linear'} 合成：</span>
          {c.factors.map((f) => `${(c.signs?.[f] ?? 1) < 0 ? '−' : ''}${f}${(c.coeffs?.[f] ?? 1) !== 1 ? `×${c.coeffs?.[f]}` : ''}`)
            .join(c.op === 'interact' ? '  ⊗  ' : '  ⊕  ')}
        </div>
      )}
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 2 }}>
        {c.kind === 'single' ? (
          <>
            <Metric k="RankIC" v={m.rank_ic as number} good={(m.rank_ic as number ?? 0) !== 0 ? Math.abs(m.rank_ic as number) >= 0.02 : undefined} />
            <Metric k="ICIR" v={m.icir as number} />
          </>
        ) : (
          <>
            <Metric k="净Sharpe" v={m.net_sharpe as number} good={m.net_sharpe == null ? undefined : (m.net_sharpe as number) >= 0} />
            <Metric k="净OOS IC" v={m.net_oos_ic as number} />
            <Metric k="NW t" v={m.nw_t as number} good={m.nw_t == null ? undefined : Math.abs(m.nw_t as number) >= 1.96} />
            <Metric k="FM t" v={m.fm_t as number} good={m.fm_t == null ? undefined : Math.abs(m.fm_t as number) >= 1.96} />
            <Metric k="封闭IC" v={m.sealed_ic as number} good={m.sealed_ic == null ? undefined : (m.sealed_ic as number) >= 0} />
          </>
        )}
      </div>
      <CodeBlock code={code} lang={lang} />
    </div>
  );
};

const Section: React.FC<{ title: string; hint?: string; cards: FactorExportCard[]; lang: Lang }> = ({ title, hint, cards, lang }) => {
  if (!cards.length) return null;
  return (
    <Card title={title} hint={hint ?? `${cards.length} 个`} pad style={{ marginBottom: 16 }}>
      {cards.map((c) => <FactorCardView key={`${c.source}-${c.func_name}`} c={c} lang={lang} />)}
    </Card>
  );
};

const FactorExport: React.FC<{ runId: string }> = ({ runId }) => {
  const [data, setData] = useState<FactorExportData | null>(null);
  const [loading, setLoading] = useState(true);
  const [lang, setLang] = useState<Lang>('python');
  const [dlMsg, setDlMsg] = useState('');
  useEffect(() => { if (!dlMsg) return; const t = window.setTimeout(() => setDlMsg(''), 2200); return () => window.clearTimeout(t); }, [dlMsg]);

  useEffect(() => {
    let alive = true; setLoading(true);
    getFactorExport(runId).then((d) => { if (alive) { setData(d && !d.error ? d : null); setLoading(false); } });
    return () => { alive = false; };
  }, [runId]);

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (!data) return <div className="artifact-pane"><Empty msg="该运行无因子产出数据（需用新引擎重新运行）" /></div>;

  const cc = data.counts || { single: data.single_factors.length, grpo: data.grpo_combos.length, mcts: data.mcts_combos.length };
  const mf = data.manifest;
  const isRust = lang === 'rust';
  const moduleCode = isRust ? (data.rust_module || '') : data.module_code;
  const moduleFile = isRust ? (data.rust_filename || 'mfa_factors_export.rs') : (data.module_filename || 'mfa_factors_export.py');

  return (
    <div className="artifact-pane">
      <div className="card" style={{ padding: '18px 22px', marginBottom: 16, background: color.goodSoft, borderLeft: `3px solid ${color.good}`, borderTopLeftRadius: 16, borderBottomLeftRadius: 16 }}>
        <div style={{ fontSize: 20, fontWeight: 600, color: color.good, letterSpacing: '-0.01em' }}>因子产出 · 对外交付</div>
        <div style={{ marginTop: 6, fontSize: 13, color: color.textMuted, lineHeight: 1.6 }}>
          把本次找到的因子整理为可记录、可解释、可执行、可对接的交付：单因子 <b className="mono" style={{ color: color.text }}>{cc.single}</b> ·
          GRPO 组合 <b className="mono" style={{ color: color.text }}>{cc.grpo}</b> · MCTS 组合 <b className="mono" style={{ color: color.text }}>{cc.mcts}</b>。
          每个因子附忠实可运行的 Python 函数（表达式 AST 提取自因子库，与引擎一致），并给出接入 Agentic 交易系统的调用规格。
        </div>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 12, alignItems: 'center' }}>
          <Segmented<Lang> value={lang} onChange={setLang}
                           options={[{ key: 'python', label: 'Python' }, { key: 'rust', label: 'Rust(polars)' }]} />
          <button className="btn" type="button"
                  onClick={async () => { if (!download(moduleFile, moduleCode)) { await writeClipboard(moduleCode); setDlMsg('下载不可用，已复制到剪贴板'); } else setDlMsg('已下载 ' + moduleFile); }}>
            ↓ 下载完整模块（{isRust ? '.rs' : '.py'}）
          </button>
          <button className="btn-ghost" type="button"
                  onClick={async () => { const j = JSON.stringify(mf, null, 2); if (!download('factor_manifest.json', j, 'application/json')) { await writeClipboard(j); setDlMsg('下载不可用，已复制到剪贴板'); } else setDlMsg('已下载 factor_manifest.json'); }}>
            ↓ 下载对接 manifest（.json）
          </button>
          <CopyBtn text={moduleCode} label="复制完整模块" />
          {dlMsg && <span style={{ fontSize: 11.5, color: color.textMuted, alignSelf: 'center' }}>{dlMsg}</span>}
        </div>
        {isRust && (
          <div style={{ fontSize: 11.5, color: color.warn, marginTop: 8, lineHeight: 1.6 }}>
            ⚠ Rust 为 polars 参考移植：公式/口径与 Python 一致，但未在本机用 Rust 工具链编译或数值校验；Python 为权威已验证实现，接入前请按你的 polars 版本核对 API 并自测。
          </div>
        )}
      </div>

      <Section title="单因子 · Single Factors" cards={data.single_factors} lang={lang} />
      <Section title="GRPO 组合 · 群体搜索" cards={data.grpo_combos} lang={lang} />
      <Section title="MCTS 组合 · 树搜索" cards={data.mcts_combos} lang={lang} />

      {/* 对外对接 */}
      <Card title="对外对接 · Agentic 接入" hint="可调用规格 + 输入 schema + 接入示例" pad style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12.5, color: color.textMuted, lineHeight: 1.6, marginBottom: 8 }}>
          下载的模块无第三方依赖（仅 numpy/pandas），可直接拷贝接入外部系统。输入面板 <b>{mf.panel_schema.row}</b>；
          买点 <span className="mono">{mf.buy_time ?? '—'}</span> · 选股分位 top <span className="mono">{mf.top_quantile != null ? `${Math.round(mf.top_quantile * 100)}%` : '—'}</span>
          {mf.panel_schema.caliber_version && <> · 口径 <span className="mono">{mf.panel_schema.caliber_version}</span></>}
          {mf.panel_schema.resolution && <> · 粒度 <span className="mono">{mf.panel_schema.resolution}</span></>}。
        </div>
        <div style={{ marginBottom: 8 }}>
          <div style={{ fontSize: 12, color: color.textMuted, marginBottom: 4 }}>面板需要的列</div>
          <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
            {mf.panel_schema.required_columns_global.map((col) => (
              <span key={col} className="mono" style={{ fontSize: 10.5, color: color.textMuted, background: color.surface2, borderRadius: 5, padding: '2px 7px' }}>{col}</span>
            ))}
          </div>
        </div>
        <div style={{ overflowX: 'auto', marginBottom: 8 }}>
          <table className="data-table dense sticky-first" style={{ width: '100%', fontSize: 12 }}>
            <thead><tr style={{ color: color.textMuted, textAlign: 'left' }}><th>调用</th><th>类型</th><th>来源</th><th>方向</th><th>信号语义</th></tr></thead>
            <tbody>
              {mf.factors.map((r) => (
                <tr key={r.name}>
                  <td className="mono" style={{ color: color.accent }}>{r.call}</td>
                  <td>{r.kind === 'combo' ? '组合' : '单因子'}</td>
                  <td>{r.source === 'single' ? '—' : r.source}</td>
                  <td className="mono">{r.direction >= 0 ? '+1' : '−1'}</td>
                  <td style={{ color: color.textMuted }}>{r.signal}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div style={{ fontSize: 12, color: color.textMuted, marginBottom: 2 }}>接入示例（外部交易 Agent 用某因子得到"今日选股"）</div>
        <CodeBlock code={mf.agent_adapter_example} lang="python" defaultOpen toggleLabel="接入示例" />
      </Card>

      {data.caveat && <div style={{ fontSize: 11.5, color: color.textFaint, lineHeight: 1.6, padding: '4px 4px 0' }}>⚠ {data.caveat}</div>}
    </div>
  );
};

export default FactorExport;
