import React, { useEffect, useState } from 'react';
import { getDossierReport } from '../../api';
import type { DossierReport as DRData } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, Badge } from '../../components/ui';
import { color } from '../../theme';

function downloadMd(name: string, text: string) {
  const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
}

const DossierReport: React.FC<{ runId: string }> = ({ runId }) => {
  const [data, setData] = useState<DRData | null>(null);
  const [loading, setLoading] = useState(true);
  const [showMd, setShowMd] = useState(false);

  useEffect(() => {
    setLoading(true);
    getDossierReport(runId).then((d) => { setData(d && !d.error ? d : null); setLoading(false); });
  }, [runId]);

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (!data) return <div className="artifact-pane"><Empty msg="该运行无尽调报告" /></div>;

  const sm = data.sections.summary || {};
  const rp = data.sections.reproducibility || {};
  const hl = data.sections.honest_limits || {};
  const dc = rp.data_coverage || {};

  return (
    <div className="artifact-pane">
      {/* 标题 + 导出 */}
      <div className="card result-banner">
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
          <div style={{ fontSize: 16, fontWeight: 600, color: color.text, flex: 1 }}>{data.title}</div>
          <button className="btn-ghost" onClick={() => downloadMd(`dossier_report_${data.run_id}.md`, data.markdown)}>导出 .md</button>
        </div>
        <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 6 }}>
          run_id <span className="mono">{data.run_id}</span> · {data.created} · 口径 {rp.caliber_version} · seed {rp.seed}
        </div>
        <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 8, lineHeight: 1.6 }}>{data.disclaimer}</div>
      </div>

      {/* ① 摘要：头条=FDR-NW */}
      <Card title="① 摘要" pad style={{ marginBottom: 14 }}>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginBottom: 8 }}>
          <span style={{ fontSize: 13, color: color.text }}>被检视候选 <span className="mono">{sm.factor_under_review}</span></span>
          <Badge tone={sm.fdr_nw_gated ? 'good' : 'bad'}>{sm.fdr_nw_gated ? '已过 FDR-NW 硬门控' : '未过 FDR-NW 硬门控'}</Badge>
          <span style={{ fontSize: 11.5, color: color.textFaint }}>头条权威：{sm.headline_authority}</span>
        </div>
        <div style={{ fontSize: 12, color: color.textMuted, lineHeight: 1.6 }}>
          辅助·评分卡整体色：{sm.auxiliary_scorecard_overall_color}（{sm.auxiliary_scorecard_note}）<br />
          辅助·封闭段：{sm.auxiliary_sealed_note}
        </div>
        <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 8 }}>{sm.evidence_hierarchy}</div>
      </Card>

      {/* ② 可复现 */}
      <Card title="② 口径与可复现" pad style={{ marginBottom: 14 }}>
        <div className="metric-row" style={{ marginTop: 0, flexWrap: 'wrap' }}>
          <span className="metric-chip"><span className="mk">口径版本</span><span className="mv">{rp.caliber_version}</span></span>
          <span className="metric-chip"><span className="mk">seed</span><span className="mv">{rp.seed}</span></span>
          <span className="metric-chip"><span className="mk">粒度</span><span className="mv">{rp.resolution}</span></span>
          <span className="metric-chip"><span className="mk">区间</span><span className="mv">{rp.range?.join('→')}</span></span>
          <span className="metric-chip"><span className="mk">往返成本(假设)</span><span className="mv">{rp.roundtrip_bps}bp</span></span>
          <span className="metric-chip"><span className="mk">可用交易日</span><span className="mv">{dc.minute_days_available}</span></span>
          <span className="metric-chip"><span className="mk">股票数</span><span className="mv">{dc.n_symbols}</span></span>
        </div>
      </Card>

      {/* ⑧ 诚实边界（核心） */}
      <Card title="⑧ 诚实边界与局限" hint="系统级根因 + 上游异常分区 + 各产物 caveat" pad style={{ marginBottom: 14 }}>
        <div style={{ fontSize: 12, color: color.text, fontWeight: 500, marginBottom: 6 }}>系统级根因局限（已登记，可能不完备）</div>
        <ul style={{ margin: '0 0 10px', paddingLeft: 18, color: color.textMuted, fontSize: 12, lineHeight: 1.7 }}>
          {(hl.system_level_data_gaps || []).map((g, i) => <li key={i}>{g}</li>)}
        </ul>
        {hl.stage_errors && hl.stage_errors.length > 0 && (
          <>
            <div style={{ fontSize: 12, color: color.bad, fontWeight: 500, margin: '8px 0 4px' }}>上游阶段异常（非数据缺口）</div>
            <ul style={{ margin: 0, paddingLeft: 18, color: color.textMuted, fontSize: 11.5 }}>
              {hl.stage_errors.map((e, i) => <li key={i}><span className="mono">{e.artifact}</span>：{String(e.error).slice(0, 120)}</li>)}
            </ul>
          </>
        )}
        {hl.local_caveats && hl.local_caveats.length > 0 && (
          <details style={{ marginTop: 10 }}>
            <summary style={{ cursor: 'pointer', fontSize: 12, color: color.textMuted }}>各产物 caveat（机械遍历去重 {hl.local_caveats.length} 条）</summary>
            <ul style={{ margin: '6px 0 0', paddingLeft: 18, color: color.textFaint, fontSize: 11, lineHeight: 1.6 }}>
              {hl.local_caveats.slice(0, 40).map((c, i) => <li key={i}>[{c.source}] {c.text}</li>)}
            </ul>
          </details>
        )}
        {hl.completeness_note && <div style={{ fontSize: 11, color: color.textFaint, marginTop: 8 }}>{hl.completeness_note}</div>}
      </Card>

      {/* 引用 + 全文预览 */}
      <Card title="⑨ 引用与全文" hint={`${data.sources?.length || 0} 条引用`} pad style={{ marginBottom: 14 }}>
        <div style={{ fontSize: 11.5, color: color.textMuted, marginBottom: 8 }}>
          每个数值可回溯到 runs/{data.run_id}/&lt;artifact&gt;.json；下方为确定性渲染的完整报告（与导出 .md 同源）。
        </div>
        <button className="btn-ghost" onClick={() => setShowMd(!showMd)}>{showMd ? '收起全文' : '展开全文（Markdown）'}</button>
        {showMd && (
          <pre style={{ marginTop: 10, padding: 12, background: color.surface2, borderRadius: 10, fontSize: 11, lineHeight: 1.6, color: color.textMuted, whiteSpace: 'pre-wrap', wordBreak: 'break-word', maxHeight: 480, overflow: 'auto' }}>
            {data.markdown}
          </pre>
        )}
      </Card>
    </div>
  );
};

export default DossierReport;
