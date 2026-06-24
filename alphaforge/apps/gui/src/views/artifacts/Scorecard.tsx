import React, { useEffect, useState } from 'react';
import { getScorecard } from '../../api';
import type { Scorecard as ScorecardData, ScorecardDim } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, Badge } from '../../components/ui';
import { color } from '../../theme';

const DOT: Record<string, string> = { green: color.good, yellow: color.warn, red: color.bad, gray: color.textFaint };
const ZH: Record<string, string> = { green: '绿', yellow: '黄', red: '红', gray: '灰' };
const ZH_SEM: Record<string, string> = { green: '良好', yellow: '关注', red: '风险', gray: '不适用' };   // 色点语义（色盲可读）

function fmtVal(v: number | null): string {
  if (v == null || Number.isNaN(v)) return '—';
  if (Math.abs(v) >= 1e7) return (v / 1e8).toFixed(2) + ' 亿';
  return v.toFixed(Math.abs(v) < 1 ? 4 : 2);
}

const Row: React.FC<{ d: ScorecardDim }> = ({ d }) => (
  <div style={{ display: 'flex', gap: 12, padding: '10px 0', borderTop: `1px solid ${color.border}`, alignItems: 'flex-start' }}>
    <span role="img" aria-label={ZH_SEM[d.color] || d.color} title={ZH_SEM[d.color] || d.color}
          style={{ width: 10, height: 10, borderRadius: 5, background: DOT[d.color], marginTop: 5, flexShrink: 0 }} />
    <div style={{ flex: 1, minWidth: 0 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <span style={{ fontSize: 13, color: color.text, fontWeight: 500 }}>{d.dimension}</span>
        <span className="mono" style={{ fontSize: 12, color: DOT[d.color] }}>{fmtVal(d.value)}{d.value != null && d.dimension.includes('成本') ? ' bp' : ''}</span>
        {d.is_assumption && <span style={{ fontSize: 10, color: color.textFaint, border: `1px solid ${color.border}`, borderRadius: 4, padding: '0 4px' }}>假设/DATA_GAP</span>}
        {!d.pit_safe && !d.is_assumption && <span style={{ fontSize: 10, color: color.textFaint, border: `1px solid ${color.border}`, borderRadius: 4, padding: '0 4px' }}>非 PIT/参考</span>}
      </div>
      <div style={{ fontSize: 11.5, color: color.textMuted, marginTop: 2, lineHeight: 1.5 }}>{d.rule}</div>
      {d.caveat && <div style={{ fontSize: 11, color: color.textFaint, marginTop: 2, lineHeight: 1.5 }}>{d.caveat}</div>}
    </div>
  </div>
);

const Scorecard: React.FC<{ runId: string }> = ({ runId }) => {
  const [data, setData] = useState<ScorecardData | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getScorecard(runId).then((d) => { setData(d && !d.error ? d : null); setLoading(false); });
  }, [runId]);

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (!data) return <div className="artifact-pane"><Empty msg="该运行无可投资性评分卡" /></div>;

  const accent = DOT[data.overall_color] ?? color.textMuted;
  const soft: string = { green: color.goodSoft, yellow: color.warnSoft, red: color.badSoft, gray: color.surface2 }[data.overall_color] ?? color.surface2;
  const core = data.dimensions.filter((d) => d.pit_safe && !d.is_assumption);
  const aux = data.dimensions.filter((d) => !(d.pit_safe && !d.is_assumption));

  return (
    <div className="artifact-pane">
      {/* 结论横幅 */}
      <div className="card result-banner" style={{ background: soft, borderLeftColor: accent }}>
        <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
          <span className="result-banner-title" style={{ color: accent }}>整体诊断：{ZH[data.overall_color]}</span>
          <Badge tone={data.gated_fdr_nw ? 'good' : 'bad'}>{data.gated_fdr_nw ? '已过硬门控 FDR-NW' : '未过硬门控'}</Badge>
          <span className="mono" style={{ fontSize: 12, color: color.textMuted }}>{data.factor}</span>
        </div>
        {data.overall_color === 'gray' && (
          <div style={{ fontSize: 12.5, color: color.textMuted, marginTop: 8 }}>核心维均无可用证据，证据不足、无法诊断（不冒充通过）。</div>
        )}
        {data.red_core_dimensions.length > 0 && (
          <div style={{ fontSize: 12.5, color: color.bad, marginTop: 8 }}>拖红核心维：{data.red_core_dimensions.join('、')}</div>
        )}
        {data.assumption_red_dimensions.length > 0 && (
          <div style={{ fontSize: 12, color: color.textMuted, marginTop: 4 }}>假设/非 PIT 维偏红（不单独翻红整体）：{data.assumption_red_dimensions.join('、')}</div>
        )}
        <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 8, lineHeight: 1.6 }}>{data.disclaimer}</div>
      </div>

      {/* 核心维（PIT 安全、非假设——可决定整体色） */}
      <Card title="核心维（研究段 PIT、非假设）" hint="任一核心维为红 → 整体红" pad style={{ marginBottom: 14 }}>
        <div style={{ fontSize: 11.5, color: color.textFaint, marginBottom: 4, lineHeight: 1.6 }}>{data.aggregation_rule}</div>
        {core.map((d) => <Row key={d.dimension} d={d} />)}
      </Card>

      {/* 参考维（假设/非 PIT——偏红只挂角标，不单独翻红整体） */}
      <Card title="参考维（假设 / 非 PIT，仅供参考）" hint="偏红不单独决定整体色" pad style={{ marginBottom: 14 }}>
        {aux.map((d) => <Row key={d.dimension} d={d} />)}
      </Card>

      {/* 软门控（critic medium，不翻转机械判定） */}
      {data.soft_objections.length > 0 && (
        <Card title="软门控提示（medium，不否决）" pad style={{ marginBottom: 14 }}>
          {data.soft_objections.map((o) => (
            <div key={o.check} style={{ fontSize: 12, color: color.warn, padding: '4px 0', lineHeight: 1.5 }}>⚠ {o.detail}</div>
          ))}
        </Card>
      )}

      <div style={{ fontSize: 11, color: color.textFaint, lineHeight: 1.6, padding: '0 4px' }}>
        硬门控 = FDR-NW（多重检验校正后显著），权威机械判定；软门控 = critic medium，仅罗列弱点、不翻转。
        本卡无加权综合分，避免黑箱化掩盖各维 caveat。
      </div>
    </div>
  );
};

export default Scorecard;
