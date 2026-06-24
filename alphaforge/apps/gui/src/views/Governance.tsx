import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getGovernance } from '../api';
import type { GovernanceResult } from '../types';
import LoadingSpinner from '../components/LoadingSpinner';
import { Callout, Card, PassBadge, Term, Empty, ArtifactError, ViewHeader } from '../components/ui';
import { color, font, fmt } from '../theme';
import { baseOption, valueAxis, tooltipStyle, barChartHeight } from '../chart';

interface Props { runId: string }

const GovernanceView: React.FC<Props> = ({ runId }) => {
  const [data, setData] = useState<GovernanceResult | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getGovernance(runId).then((d) => { setData(d); setLoading(false); });
  }, [runId]);

  if (loading) return <div className="view"><LoadingSpinner /></div>;
  if (!data) return <div className="view"><ViewHeader title="治理" /><Empty /></div>;
  if (data.error) return <ArtifactError msg={data.error} />;

  const dsr = data.dsr ?? [];
  const dsrRev = [...dsr].reverse();
  const dsrOption = dsr.length > 0
    ? baseOption({
        tooltip: {
          trigger: 'axis' as const,
          axisPointer: { type: 'shadow' as const },
          ...tooltipStyle,
          formatter: (ps: { dataIndex: number }[]) => {
            const d = dsrRev[ps[0]?.dataIndex ?? 0];
            return `${d?.factor_id}<br/>DSR：${fmt(d?.dsr)}（${d?.pass ? '通过' : '未通过'}）`;
          },
        },
        grid: { top: 12, bottom: 36, left: 170, right: 56, containLabel: true },
        xAxis: valueAxis('DSR'),
        yAxis: {
          type: 'category' as const,
          data: dsrRev.map((d) => d.factor_id),
          axisLabel: {
            color: color.textMuted, fontSize: 11, fontFamily: font.mono, interval: 0,
            formatter: (s: string) => (s.length > 20 ? s.slice(0, 19) + '…' : s),
          },
          axisLine: { lineStyle: { color: color.border } },
          axisTick: { show: false },
        },
        series: [{
          type: 'bar' as const,
          barMaxWidth: 18,
          label: {
            show: true, position: 'right' as const, color: color.textMuted, fontSize: 10.5,
            fontFamily: font.mono, formatter: (p: { value: number | null }) => fmt(p.value, 3),
          },
          data: dsrRev.map((d) => ({ value: d.dsr, itemStyle: { color: d.pass ? color.good : color.bad, borderRadius: [0, 5, 5, 0] } })),
        }],
      })
    : {};

  const nlPass = (data.no_lookahead?.results ?? []).filter((r) => r.pass).length;
  const nlTotal = data.no_lookahead?.results?.length ?? 0;
  const tc = data.trial_counter;
  const oos = data.oos_walk_forward;

  return (
    <div className="view">
      <ViewHeader title="治理" subtitle="无未来函数、多重检验校正与过拟合门控的合规审查" />

      {(tc || oos) && (
        <div className="grid grid-3" style={{ marginBottom: 20 }}>
          <Card pad title={<Term tip="贯穿 36 组合 / 搜寻 / 发现的全局试验计数对象。DSR 多重检验紧缩用其作分母，替代易低估的因子数。">全局试验数 n_trials</Term>}>
            <div style={{ fontSize: 22, fontWeight: 600, color: color.accent, fontFamily: font.mono }}>
              {tc?.n_trials ?? data.n_trials_global ?? '—'}
            </div>
            {tc && (
              <div style={{ fontSize: 11, color: color.textFaint, marginTop: 4, lineHeight: 1.5 }}>
                计划 {tc.planned_total} · 已执行 {tc.realized_total}
                {Object.entries(tc.planned).length > 0 && (
                  <div className="mono" style={{ marginTop: 2 }}>
                    {Object.entries(tc.planned).map(([k, v]) => `${k}:${v}`).join(' · ')}
                  </div>
                )}
              </div>
            )}
          </Card>
          <Card pad title={<Term tip="purged walk-forward：滚动扩窗，train 与 test 间留 embargo 隔离带切断次日标签泄漏。比单一封闭窗口更能反映样本外稳定性。">样本外 walk-forward IC</Term>}>
            {oos && oos.n_folds > 0 ? (
              <>
                <div style={{ fontSize: 22, fontWeight: 600, color: (oos.oos_ic_mean ?? 0) >= 0 ? color.good : color.bad, fontFamily: font.mono }}>
                  {fmt(oos.oos_ic_mean, 4)}
                </div>
                <div style={{ fontSize: 11, color: color.textFaint, marginTop: 4 }}>
                  {oos.factor} · {oos.n_folds} 折 · 符号一致 {oos.oos_sign_consistency != null ? (oos.oos_sign_consistency * 100).toFixed(0) + '%' : '—'}
                </div>
              </>
            ) : <Empty msg="交易日不足以分折" />}
          </Card>
          <Card pad title="过门控因子（FDR）">
            <div style={{ fontSize: 22, fontWeight: 600, color: (data.n_gated ?? 0) > 0 ? color.good : color.warn, fontFamily: font.mono }}>
              {data.n_gated ?? 0}
            </div>
            <div className="mono" style={{ fontSize: 11, color: color.textFaint, marginTop: 4 }}>
              {(data.gated_top_factors ?? []).slice(0, 3).join(' · ') || '无（回退最强 |IC|）'}
            </div>
          </Card>
        </div>
      )}

      <Callout
        what={
          <>
            治理模块验证因子的统计合规性：
            <Term tip="检查因子在 t 时刻的取值是否只用到 t 时刻及之前的信息，避免使用未来数据导致虚高">无未来函数</Term>检查、
            基于 t 检验的 <Term tip="False Discovery Rate：多重假设检验下控制假阳性比例的校正方法">FDR</Term> 多重检验校正、
            <Term tip="Deflated Sharpe Ratio：扣除多次试验导致的选择性偏差后的夏普比率，>0 且通过阈值才可信">DSR</Term> 与
            <Term tip="Probability of Backtest Overfitting：回测过拟合概率，越低越好，过高说明样本内最优在样本外大概率失效">PBO</Term> 门控。
          </>
        }
        read={[
          <>三张门控卡片给出整体结论：全部通过方可将因子纳入正式库。</>,
          <>DSR 条形图中绿色为通过、红色为未通过；FDR 表中 p 值低于阈值（绿色）即统计显著。</>,
        ]}
      />

      <div className="grid grid-3" style={{ marginBottom: 20 }}>
        <Card pad title="无未来函数">
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <PassBadge pass={data.no_lookahead?.all_pass ?? false} />
            <span style={{ fontSize: 12, color: color.textMuted }}>{nlPass}/{nlTotal} 通过</span>
          </div>
        </Card>
        <Card pad title="FDR 门控">
          {data.fdr ? (
            <div style={{ fontSize: 13, color: color.text }}>
              <span className="mono" style={{ color: color.accent }}>{data.fdr.n_significant}</span>
              <span style={{ color: color.textFaint }}> / {data.fdr.n} 显著</span>
              <div style={{ fontSize: 11, color: color.textFaint, marginTop: 4 }}>阈值 {data.fdr.threshold}</div>
            </div>
          ) : <Empty msg="N/A" />}
        </Card>
        <Card pad title="PBO 门控">
          {data.pbo ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <PassBadge pass={data.pbo.pass} />
              <span className="mono" style={{ fontSize: 13, color: color.text }}>{fmt(data.pbo.pbo)}</span>
            </div>
          ) : <Empty msg="N/A" />}
        </Card>
      </div>

      <div className="grid grid-2">
        <Card title="无未来函数检查" pad={false}>
          {nlTotal === 0 ? <Empty /> : (
            <table className="tbl">
              <thead><tr><th>因子 ID</th><th style={{ textAlign: 'right' }}>最大差值</th><th>状态</th></tr></thead>
              <tbody>
                {(data.no_lookahead?.results ?? []).map((r, i) => (
                  <tr key={i}>
                    <td className="mono" style={{ color: color.accent }}>{r.factor_id}</td>
                    <td className="mono" style={{ textAlign: 'right' }}>{r.max_diff?.toFixed(6) ?? '—'}</td>
                    <td><PassBadge pass={r.pass} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {dsr.length > 0 && (
            <Card title="DSR 门控" pad>
              <ReactECharts option={dsrOption} style={{ height: barChartHeight(dsr.length, 30, 60) }} />
            </Card>
          )}
          {data.fdr && (data.fdr.tstats?.length ?? 0) > 0 && (
            <Card title="FDR t 统计量" pad={false}>
              <table className="tbl">
                <thead><tr><th style={{ textAlign: 'right' }}>因子 ID</th><th style={{ textAlign: 'right' }}>IC t-stat</th><th style={{ textAlign: 'right' }}>p 值</th></tr></thead>
                <tbody>
                  {(data.fdr.tstats ?? []).map((t, i) => (
                    <tr key={i}>
                      <td className="mono" style={{ color: color.accent, textAlign: 'right' }}>{t.factor_id}</td>
                      <td className="mono" style={{ textAlign: 'right' }}>{fmt(t.ic_tstat)}</td>
                      <td className="mono" style={{ textAlign: 'right', color: (t.p_value ?? 1) < (data.fdr?.threshold ?? 0.05) ? color.good : color.textMuted }}>
                        {fmt(t.p_value)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
};

export default GovernanceView;
