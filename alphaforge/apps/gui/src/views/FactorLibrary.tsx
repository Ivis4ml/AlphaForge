import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getFactors, getSingleFactor } from '../api';
import type { Factors, SingleFactor } from '../types';
import LoadingSpinner from '../components/LoadingSpinner';
import { Callout, Card, Term, Empty, ViewHeader } from '../components/ui';
import { color, font } from '../theme';
import { baseOption, valueAxis, tooltipStyle, barChartHeight, correlationHeatmapOption } from '../chart';
import { buildICCorrelation } from '../corr';

interface Props { runId: string }

const FactorLibrary: React.FC<Props> = ({ runId }) => {
  const [factors, setFactors] = useState<Factors | null>(null);
  const [sf, setSf] = useState<SingleFactor | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    Promise.all([getFactors(runId), getSingleFactor(runId)]).then(([f, s]) => {
      setFactors(f);
      setSf(s);
      setLoading(false);
    });
  }, [runId]);

  if (loading) return <div className="view"><LoadingSpinner /></div>;
  if (!factors) return <div className="view"><ViewHeader title="因子库" /><Empty /></div>;

  const rankingData = sf?.ranking
    ? [...sf.ranking].sort((a, b) => Math.abs(b.rank_ic) - Math.abs(a.rank_ic))
    : (factors.metadata ?? []).map((m) => ({
        factor_id: m.factor_id,
        category: m.category,
        horizon_class: m.horizon_class,
        rank_ic: sf?.factors?.[m.factor_id]?.overall?.rank_ic_mean ?? 0,
        icir: sf?.factors?.[m.factor_id]?.overall?.icir_mean ?? 0,
      }));
  // 是否有真实 IC 评估：无（如所选运行未做单因子评估）则不画全 0 的误导性柱图
  const hasIC = rankingData.some((r) => (r.rank_ic ?? 0) !== 0);

  const rankRev = [...rankingData].reverse();
  const barOption = baseOption({
    tooltip: {
      trigger: 'axis' as const,
      axisPointer: { type: 'shadow' as const },
      ...tooltipStyle,
      formatter: (ps: { dataIndex: number }[]) => {
        const r = rankRev[ps[0]?.dataIndex ?? 0];
        return `${r?.factor_id}<br/>RankIC：${r?.rank_ic?.toFixed(4)}（${(r?.rank_ic ?? 0) >= 0 ? '正向' : '反向'}）`;
      },
    },
    grid: { left: 150, right: 56, top: 12, bottom: 36, containLabel: true },
    xAxis: valueAxis('|RankIC|'),
    yAxis: {
      type: 'category' as const,
      data: rankRev.map((r) => r.factor_id),
      axisLabel: {
        color: color.textMuted, fontSize: 11, fontFamily: font.mono, interval: 0,
        formatter: (s: string) => (s.length > 18 ? s.slice(0, 17) + '…' : s),
      },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
    },
    series: [{
      type: 'bar' as const,
      barMaxWidth: 16,
      label: {
        show: true, position: 'right' as const, color: color.textMuted, fontSize: 10.5,
        fontFamily: font.mono, formatter: (p: { value: number }) => p.value.toFixed(3),
      },
      data: rankRev.map((r) => ({
        value: Math.abs(r.rank_ic),
        itemStyle: { color: r.rank_ic >= 0 ? color.good : color.bad, borderRadius: [0, 5, 5, 0] },
      })),
    }],
  });

  const corr = buildICCorrelation(sf, 12);

  return (
    <div className="view">
      <ViewHeader title="因子库" subtitle={`${factors.n_factors} 个基础因子 · 短期反转 / 动量 / 量价 / 波动 / 流动性 / 资金流`} />

      <Callout
        what={
          <>
            因子库列出每个基础因子的类别、期限分类、公式与经济学机制。右图按
            <Term tip="排序信息系数的绝对值：因子值排名与未来收益排名相关性的强度，越大说明选股能力越强（不论正负向）">|RankIC|</Term>
            从大到小排列，量化各因子的预测强度。
          </>
        }
        read={[
          <>条形<strong style={{ color: color.good }}>绿色</strong>为正向因子（因子值越高未来收益越高），<strong style={{ color: color.bad }}>红色</strong>为反向因子。</>,
          <>表格中“方向”列的 +1 / −1 即因子的默认使用方向；公式与机制列悬停可看完整内容。</>,
        ]}
      />

      <div className="grid" style={{ gridTemplateColumns: 'minmax(0,1fr) 400px' }}>
        <Card pad={false} title={undefined}>
          <div style={{ overflowX: 'auto' }}>
            <table className="tbl">
              <thead>
                <tr>
                  {['因子 ID', '类别', 'Horizon', '公式', '机制', '方向', '风险标签'].map((h) => (
                    <th key={h} style={{ whiteSpace: 'nowrap' }}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {(factors.metadata ?? []).map((m) => (
                  <tr key={m.factor_id}>
                    <td className="mono" style={{ color: color.accent, whiteSpace: 'nowrap' }}>{m.factor_id}</td>
                    <td style={{ color: color.textMuted, whiteSpace: 'nowrap' }}>{m.category}</td>
                    <td style={{ color: color.textMuted, whiteSpace: 'nowrap' }}>{m.horizon_class}</td>
                    <td
                      className="mono"
                      style={{ fontSize: 11, maxWidth: 180, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                      title={m.formula}
                    >
                      {m.formula}
                    </td>
                    <td
                      style={{ color: color.textFaint, maxWidth: 200, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                      title={m.mechanism}
                    >
                      {m.mechanism}
                    </td>
                    <td className="mono" style={{ textAlign: 'center', color: m.default_direction > 0 ? color.good : color.bad }}>
                      {m.default_direction > 0 ? '+1' : '−1'}
                    </td>
                    <td style={{ color: color.textMuted, whiteSpace: 'nowrap' }}>{m.risk_tag}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>

        <Card title="|RankIC| 排名" pad>
          {rankingData.length === 0 ? <Empty /> : !hasIC ? (
            <Empty msg="该运行未做单因子 IC 评估（请在状态条选择一次「全链路」运行查看 RankIC）" />
          ) : (
            <ReactECharts option={barOption} style={{ height: barChartHeight(rankingData.length, 28, 60) }} />
          )}
        </Card>
      </div>

      {/* 因子相关性热力图（IC 时序相关近似冗余度） */}
      <Card
        title="因子相关性热力图"
        hint="按 |RankIC| 前 12 因子 · IC 时序相关"
        pad
        style={{ marginTop: 16 }}
      >
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 10 }}>
          读图：颜色为两因子 IC 时间序列的 <Term tip="两个因子的逐日 IC 在公共交易日上的皮尔逊相关绝对值；越接近 1 表示二者提供的预测信息越接近（冗余），组合时应避免同时纳入">|相关|</Term>，越深越冗余；对角线恒为 1。深色成片说明该组因子重复，建议择优保留。
        </div>
        {corr ? (
          <ReactECharts
            option={correlationHeatmapOption(corr.ids, corr.matrix)}
            style={{ height: Math.max(320, corr.ids.length * 26 + 130) }}
          />
        ) : (
          <Empty msg="该运行的单因子 IC 时序不足，无法在客户端计算相关性" />
        )}
      </Card>
    </div>
  );
};

export default FactorLibrary;
