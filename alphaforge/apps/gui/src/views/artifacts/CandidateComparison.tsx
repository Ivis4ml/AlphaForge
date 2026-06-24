import React, { useEffect, useState } from 'react';
import { getCandidateComparison } from '../../api';
import type { CandidateComparison as CCData, CandidateCard } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, Badge } from '../../components/ui';
import { color } from '../../theme';

const DOT: Record<string, string> = { green: color.good, yellow: color.warn, red: color.bad, gray: color.textFaint };
const ZH: Record<string, string> = { green: '绿', yellow: '黄', red: '红', gray: '灰' };

function f(v: number | null | undefined, d = 2): string {
  return v == null || Number.isNaN(v) ? '—' : v.toFixed(d);
}

// 候选行：排名 + 标签 + 整体灯 + 门控 + 各维色点条 + 关键指标。点击展开各维明细。
const Row: React.FC<{ c: CandidateCard }> = ({ c }) => {
  const [open, setOpen] = useState(false);
  return (
    <div style={{ borderTop: `1px solid ${color.border}`, padding: '10px 0' }}>
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', cursor: 'pointer' }} onClick={() => setOpen(!open)}>
        <span className="mono" style={{ fontSize: 12, color: color.textFaint, width: 18 }}>#{c.rank}</span>
        <span role="img" aria-label={`综合诊断 ${ZH[c.overall_color] || c.overall_color}`} title={`综合诊断：${ZH[c.overall_color] || c.overall_color}`}
              style={{ width: 10, height: 10, borderRadius: 5, background: DOT[c.overall_color], flexShrink: 0 }} />
        <span style={{ fontSize: 13, color: color.text, fontWeight: 500, flex: 1, minWidth: 120, wordBreak: 'break-all' }}>{c.label}</span>
        {c.kind === 'single'
          ? <Badge tone={c.gated_fdr_nw ? 'good' : 'neutral'}>{c.gated_fdr_nw ? 'FDR-NW 过门控' : 'FDR-NW 未过'}</Badge>
          : <Badge tone="neutral">NW/FM{c.combo_sig_level ? `·${c.combo_sig_level}` : ''}（未跨候选校正）</Badge>}
        {/* 各维色点条 */}
        <span style={{ display: 'flex', gap: 3 }}>
          {c.dimensions.map((d, i) => (
            <span key={i} role="img" aria-label={`${d.dimension} ${ZH[d.color]}`} title={`${d.dimension}: ${ZH[d.color]}`} style={{ width: 8, height: 8, borderRadius: 2, background: DOT[d.color] }} />
          ))}
        </span>
        <span className="metric-chip"><span className="mk">绿核心维</span><span className="mv">{c.core_green_count}</span></span>
        <span className="metric-chip"><span className="mk">同号一致</span><span className="mv">{c.same_sign_consistency == null ? '—' : (c.same_sign_consistency * 100).toFixed(0) + '%'}</span></span>
        <span className="metric-chip" title="搜索奖励维，仅平手决胜"><span className="mk">netSharpe*</span><span className="mv">{f(c.net_sharpe)}</span></span>
        <span className="metric-chip"><span className="mk">净β</span><span className="mv">{f(c.net_beta)}</span></span>
      </div>
      {open && (
        <div style={{ marginTop: 8, marginLeft: 28, display: 'grid', gap: 4 }}>
          {c.dimensions.map((d, i) => (
            <div key={i} style={{ display: 'flex', gap: 8, alignItems: 'baseline', fontSize: 11.5 }}>
              <span style={{ width: 8, height: 8, borderRadius: 4, background: DOT[d.color], flexShrink: 0, alignSelf: 'center' }} />
              <span style={{ color: color.textMuted, minWidth: 150 }}>{d.dimension}</span>
              <span style={{ color: color.textFaint, flex: 1 }}>{d.rule}{d.is_assumption ? ' · 假设/DATA_GAP' : (!d.pit_safe ? ' · 非 PIT/参考' : '')}</span>
            </div>
          ))}
          {c.combo_caveat && <div style={{ fontSize: 11, color: color.textFaint, marginTop: 2 }}>{c.combo_caveat}</div>}
        </div>
      )}
    </div>
  );
};

const CandidateComparison: React.FC<{ runId: string }> = ({ runId }) => {
  const [data, setData] = useState<CCData | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getCandidateComparison(runId).then((d) => { setData(d && !d.error ? d : null); setLoading(false); });
  }, [runId]);

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (!data || data.available === false) return <div className="artifact-pane"><Empty msg={data?.reason || '该运行无候选对比'} /></div>;

  return (
    <div className="artifact-pane">
      <div className="card result-banner">
        <div style={{ fontSize: 15, fontWeight: 600, color: color.text }}>候选对比与决策层 · 高 IC ≠ 可投资</div>
        <div style={{ fontSize: 12.5, color: color.textMuted, marginTop: 6, lineHeight: 1.6 }}>
          把同一套尽调标准应用到所有候选，按<b>透明字典序</b>（核心维绿灯数 → 研究段同号一致性 → net Sharpe）层内排序。
          单因子与组合<b>分两层永不混排</b>。<span style={{ color: color.warn }}>net Sharpe 是搜索被优化量、仅平手决胜（带 *）</span>。
        </div>
        {data.caliber && (
          <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 6 }}>
            统一口径：买/卖 {data.caliber.buy_time}/{data.caliber.sell_time} · top {(data.caliber.top_quantile * 100).toFixed(0)}% · rank 加权 · 成本 {data.caliber.roundtrip_bps}bp · research 段
          </div>
        )}
        <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 8, lineHeight: 1.6 }}>{data.disclaimer}</div>
      </div>

      <Card title="第一层 · 过 FDR-NW 硬门控的单因子" hint="已多重检验校正" pad style={{ marginBottom: 14 }}>
        {data.single_layer.length ? data.single_layer.map((c) => <Row key={`s-${c.rank}-${c.label}`} c={c} />) : <Empty msg="无过门控单因子候选" />}
      </Card>

      <Card title="第二层 · 探索性 GRPO 组合" hint="NW/FM 单独显著（未跨候选 FDR 校正，DATA_GAP）" pad style={{ marginBottom: 14 }}>
        <div style={{ fontSize: 11.5, color: color.textFaint, marginBottom: 4, lineHeight: 1.6 }}>
          组合系多目标搜索产出（过拟合通道）；与单因子门控不等价，故分层、gated 标 NA。
        </div>
        {data.combo_layer.length ? data.combo_layer.map((c) => <Row key={`c-${c.rank}-${c.label}`} c={c} />) : <Empty msg="无组合候选" />}
      </Card>

      {data.sealed_review && data.sealed_review.length > 0 && (
        <Card title="封闭段一次性核对（灰显 · 不参与排序）" pad style={{ marginBottom: 14 }}>
          <div style={{ fontSize: 11.5, color: color.textFaint, marginBottom: 8 }}>各组合封闭段仅评一次；仅供事后核对，绝不反馈进候选选择。</div>
          {data.sealed_review.map((s, i) => (
            <div key={i} style={{ display: 'flex', gap: 10, padding: '4px 0', fontSize: 12, color: color.textMuted, borderTop: i ? `1px solid ${color.border}` : undefined }}>
              <span style={{ flex: 1, wordBreak: 'break-all' }}>{s.label}</span>
              <span className="mono" style={{ color: color.textFaint }}>sealed IC {f(s.sealed_ic, 4)}</span>
            </div>
          ))}
        </Card>
      )}

      <div style={{ fontSize: 11, color: color.textFaint, lineHeight: 1.6, padding: '0 4px' }}>{data.ranking_rule}</div>
    </div>
  );
};

export default CandidateComparison;
