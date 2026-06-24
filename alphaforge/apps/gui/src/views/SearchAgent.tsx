import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getAgentSearch } from '../api';
import type { AgentSearch, AgentCandidate } from '../types';
import LoadingSpinner from '../components/LoadingSpinner';
import { Callout, Stat, Card, Badge, PassBadge, Term, Empty, ViewHeader, Num } from '../components/ui';
import { color, font, fmt, llmLabel } from '../theme';
import { baseOption, categoryAxis, valueAxis } from '../chart';

interface Props { runId: string }

const CandidateCard: React.FC<{ c: AgentCandidate }> = ({ c }) => (
  <div
    className="card hoverable"
    style={{ borderLeft: `3px solid ${c.beats_parent ? color.good : color.borderStrong}`, padding: '12px 14px', marginBottom: 8 }}
  >
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6, flexWrap: 'wrap' }}>
      <span className="mono" style={{ fontSize: 12.5, color: color.accent, fontWeight: 600 }}>{c.candidate_id}</span>
      {c.base && <span style={{ fontSize: 11, color: color.textFaint }}>← {c.base}</span>}
      <PassBadge pass={c.prescreen?.pass ?? false} trueLabel="预筛通过" falseLabel="预筛未通过" />
      {c.beats_parent && <Badge tone="good">↑ 超越母因子</Badge>}
    </div>
    <code
      style={{
        display: 'block', fontFamily: font.mono, fontSize: 11, color: color.text,
        background: color.bg, border: `1px solid ${color.border}`, borderRadius: 6,
        padding: '6px 9px', marginBottom: 6, overflowX: 'auto',
      }}
    >
      {c.formula}
    </code>
    <div style={{ fontSize: 11.5, color: color.textMuted, marginBottom: 8, lineHeight: 1.6 }}>{c.mechanism}</div>
    <div style={{ display: 'flex', gap: 16, fontSize: 11.5, flexWrap: 'wrap' }}>
      <span>RankIC：<Num v={c.rank_ic} /></span>
      <span>ICIR：<span className="mono" style={{ color: color.text }}>{fmt(c.icir)}</span></span>
      {c.prescreen?.max_abs_corr_existing != null && (
        <span>最大相关：<span className="mono" style={{ color: color.warn }}>{fmt(c.prescreen.max_abs_corr_existing)}</span></span>
      )}
    </div>
  </div>
);

const SearchAgentView: React.FC<Props> = ({ runId }) => {
  const [data, setData] = useState<AgentSearch | null>(null);
  const [loading, setLoading] = useState(true);
  const [expandedRound, setExpandedRound] = useState<number | null>(0);

  useEffect(() => {
    setLoading(true);
    getAgentSearch(runId).then((d) => { setData(d); setLoading(false); });
  }, [runId]);

  if (loading) return <div className="view"><LoadingSpinner /></div>;
  if (!data) return <div className="view"><ViewHeader title="搜寻 Agent" /><Empty /></div>;

  const allCandidates = (data.rounds ?? []).flatMap((r) => r.candidates ?? []);
  const mc = data.marginal_contribution;
  const marginalOption = mc
    ? baseOption({
        grid: { top: 14, bottom: 30, left: 56, right: 20, containLabel: true },
        xAxis: categoryAxis(['原始 RankIC', '残差 RankIC']),
        yAxis: valueAxis(),
        series: [
          {
            type: 'bar' as const,
            barMaxWidth: 44,
            data: [
              { value: mc.raw_rank_ic, itemStyle: { color: color.accent, borderRadius: [3, 3, 0, 0] } },
              { value: mc.residual_rank_ic, itemStyle: { color: color.good, borderRadius: [3, 3, 0, 0] } },
            ],
          },
        ],
      })
    : {};

  return (
    <div className="view">
      <ViewHeader title="搜寻 Agent" subtitle="基于现有因子库的 LLM 变体搜寻与多因子边际贡献评估" />

      <Callout
        what={
          <>
            搜寻 Agent 以现有因子为母本，用 LLM 生成变体候选，经
            <Term tip="用相关性过滤去掉与已有因子高度重复的候选，避免冗余">预筛</Term>与单因子回测后，
            选出最优新因子并评估其对多因子组合的
            <Term tip="新因子相对已有因子集合的残差信息系数，衡量它带来的、无法被已有因子解释的新增预测力">边际贡献</Term>。
          </>
        }
        read={[
          <>展开每一轮可看到全部候选；绿色左边框与“超越母因子”徽章表示该候选优于其母本。</>,
          <>右侧“边际贡献”对比原始 RankIC 与剔除已有因子后的残差 RankIC，残差越高说明新增信息越多。</>,
        ]}
      />

      <div className="grid grid-4" style={{ marginBottom: 24 }}>
        <Stat label="搜寻模式" value={data.mode ?? '—'} />
        <Stat label="推理引擎" value={llmLabel(data.provider)} tone="accent" />
        <Stat label="已发现因子" value={data.n_discovered ?? allCandidates.length} mono />
        <Stat label="搜寻轮次" value={data.rounds?.length ?? 0} mono />
      </div>

      <div className="grid" style={{ gridTemplateColumns: 'minmax(0,1fr) 320px' }}>
        <div>
          {data.best_new_factor && (
            <div style={{ marginBottom: 18 }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: color.good }}>★ 最优新因子</div>
              <CandidateCard c={data.best_new_factor} />
            </div>
          )}

          <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 10, color: color.text }}>搜寻轮次时间线</div>
          {(data.rounds ?? []).map((round, ri) => (
            <div key={ri} style={{ marginBottom: 10 }}>
              <button
                onClick={() => setExpandedRound(expandedRound === ri ? null : ri)}
                className="card"
                style={{
                  width: '100%', textAlign: 'left', cursor: 'pointer',
                  display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                  padding: '11px 16px', color: color.text, fontSize: 13, background: color.surface2,
                }}
              >
                <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span style={{ color: color.textFaint }}>{expandedRound === ri ? '▾' : '▸'}</span>
                  第 {round.round} 轮
                </span>
                <span style={{ color: color.textFaint, fontSize: 12, display: 'flex', gap: 8, alignItems: 'center' }}>
                  {round.candidates?.length ?? 0} 个候选
                  {(round.candidates ?? []).some((c) => c.beats_parent) && <Badge tone="good">有超越</Badge>}
                </span>
              </button>
              {expandedRound === ri && (
                <div style={{ padding: '10px 0' }}>
                  {(round.candidates ?? []).map((c) => <CandidateCard key={c.candidate_id} c={c} />)}
                </div>
              )}
            </div>
          ))}
        </div>

        <div>
          <Card title="基础因子排名" pad style={{ marginBottom: 16 }}>
            {(data.base_top ?? []).length === 0 ? <Empty /> : (data.base_top ?? []).map((b) => (
              <div
                key={b.factor_id}
                style={{ display: 'flex', justifyContent: 'space-between', padding: '6px 0', borderBottom: `1px solid ${color.border}`, fontSize: 12 }}
              >
                <span className="mono" style={{ color: color.accent, fontSize: 11 }}>{b.factor_id}</span>
                <Num v={b.rank_ic} />
              </div>
            ))}
          </Card>

          {mc && (
            <Card title="边际贡献" hint={mc.new_factor} pad>
              <ReactECharts option={marginalOption} style={{ height: 160 }} />
              <div style={{ marginTop: 8, fontSize: 11.5, color: color.textMuted, display: 'flex', justifyContent: 'space-between' }}>
                <span>残差 ICIR</span>
                <span className="mono" style={{ color: color.text }}>{fmt(mc.residual_icir)}</span>
              </div>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
};

export default SearchAgentView;
