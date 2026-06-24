import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getSingleFactor, getMarketState } from '../api';
import type { SingleFactor, FactorDetail, Heatmap, MarketState } from '../types';
import LoadingSpinner from '../components/LoadingSpinner';
import { Callout, Stat, Card, Term, Empty, ViewHeader, Num, Segmented } from '../components/ui';
import { color, font, fmt, fmtPct, DIVERGING_SCALE } from '../theme';
import { baseOption, categoryAxis, valueAxis, tooltipStyle, divergingBar } from '../chart';

interface Props { runId: string }
type Quantile = 'return_top10' | 'return_top5' | 'return_top1';
const QLABEL: Record<Quantile, string> = { return_top10: 'top10%', return_top5: 'top5%', return_top1: 'top1%' };

const Backtest: React.FC<Props> = ({ runId }) => {
  const [sf, setSf] = useState<SingleFactor | null>(null);
  const [ms, setMs] = useState<MarketState | null>(null);
  const [loading, setLoading] = useState(true);
  const [selectedFactor, setSelectedFactor] = useState('');
  const [quantile, setQuantile] = useState<Quantile>('return_top10');

  useEffect(() => {
    setLoading(true);
    Promise.all([getSingleFactor(runId), getMarketState(runId)]).then(([d, m]) => {
      setSf(d);
      setMs(m && !('error' in (m as unknown as Record<string, unknown>)) ? m : null);
      const keys = d?.factors ? Object.keys(d.factors) : [];
      setSelectedFactor(keys[0] ?? '');
      setLoading(false);
    });
  }, [runId]);

  if (loading) return <div className="view"><LoadingSpinner /></div>;
  if (!sf || !sf.factors) return <div className="view"><ViewHeader title="回测" /><Empty /></div>;

  const factorIds = Object.keys(sf.factors);
  const fd: FactorDetail | null = selectedFactor ? sf.factors[selectedFactor] ?? null : null;

  const heatmapOption = (title: string, hm: Heatmap | undefined, isPct: boolean) => {
    if (!hm) return {};
    const cells: [number, number, number | null][] = [];
    (hm.matrix ?? []).forEach((row, ri) => {
      (row ?? []).forEach((v, ci) => {
        cells.push([ci, ri, v == null ? null : parseFloat((isPct ? v * 100 : v).toFixed(4))]);
      });
    });
    const flat = cells.map((c) => c[2]).filter((v): v is number => v != null);
    const absMax = flat.length ? Math.max(...flat.map(Math.abs)) : 1;
    return {
      backgroundColor: 'transparent',
      title: { text: title, textStyle: { color: color.textMuted, fontSize: 12, fontWeight: 'normal' }, top: 0, left: 0 },
      tooltip: {
        ...tooltipStyle,
        formatter: (p: { value: [number, number, number | null] }) =>
          `买入 ${hm.buy_times[p.value[1]] ?? ''} · 卖出 ${hm.sell_times[p.value[0]] ?? ''}<br/>${title}：${
            p.value[2] == null ? '—' : p.value[2] + (isPct ? '%' : '')
          }`,
      },
      grid: { top: 34, bottom: 50, left: 56, right: 70, containLabel: true },
      xAxis: { type: 'category' as const, data: hm.sell_times, axisLabel: { color: color.textFaint, fontSize: 10, rotate: 30 }, axisLine: { lineStyle: { color: color.border } }, splitArea: { show: true } },
      yAxis: { type: 'category' as const, data: hm.buy_times, axisLabel: { color: color.textFaint, fontSize: 10 }, axisLine: { lineStyle: { color: color.border } }, splitArea: { show: true } },
      visualMap: {
        min: -absMax, max: absMax, calculable: true,
        inRange: { color: DIVERGING_SCALE },
        textStyle: { color: color.textMuted, fontSize: 10 },
        right: 0, top: 'center', orient: 'vertical' as const, itemWidth: 10,
      },
      series: [{ type: 'heatmap' as const, data: cells, itemStyle: { borderColor: color.bg, borderWidth: 1 }, emphasis: { itemStyle: { shadowBlur: 6, shadowColor: 'rgba(0,0,0,0.5)' } } }],
    };
  };

  const icTimeseriesOption = () => {
    const ts = fd?.ic_timeseries_repr ?? [];
    if (ts.length === 0) return {};
    return baseOption({
      grid: { top: 18, bottom: 44, left: 50, right: 20, containLabel: true },
      xAxis: categoryAxis(ts.map((t) => t.trade_date), 30),
      yAxis: valueAxis('RankIC'),
      series: [
        {
          name: 'RankIC', type: 'line' as const, data: ts.map((t) => t.rank_ic), smooth: true,
          showSymbol: false, lineStyle: { color: color.accent, width: 2 },
          areaStyle: { color: 'rgba(60,84,136,0.10)' },
          markLine: { silent: true, symbol: 'none', lineStyle: { color: color.borderStrong, type: 'dashed' as const }, data: [{ yAxis: 0 }], label: { show: false } },
        },
      ],
    });
  };

  const periodIcOption = () => {
    const pi = fd?.period_ic;
    if (!pi) return {};
    const periods = Object.keys(pi);
    return baseOption({
      grid: { top: 18, bottom: 30, left: 56, right: 16, containLabel: true },
      xAxis: categoryAxis(periods),
      yAxis: valueAxis('RankIC'),
      series: [{ type: 'bar' as const, barMaxWidth: 40, data: divergingBar(periods.map((p) => pi[p])) }],
    });
  };

  // 市场状态时间线：波动 / 趋势 regime 着色 + 已实现波动率折线
  const days = (ms?.daily_state ?? []).filter((d) => d.vol_regime || d.trend_regime || d.realized_vol != null);
  const VOL_COLOR: Record<string, string> = { high_vol: color.bad, low_vol: color.good };
  const TREND_COLOR: Record<string, string> = { up: color.good, down: color.bad, range: color.warn };
  const TREND_LABEL: Record<string, string> = { up: '上行', down: '下行', range: '震荡' };
  const VOL_LABEL: Record<string, string> = { high_vol: '高波动', low_vol: '低波动' };
  const regimeOption = baseOption({
    tooltip: {
      trigger: 'axis' as const,
      ...tooltipStyle,
      formatter: (ps: { dataIndex: number }[]) => {
        const d = days[ps[0]?.dataIndex ?? 0];
        return `${d?.trade_date}<br/>波动：${VOL_LABEL[d?.vol_regime ?? ''] ?? '—'} · 趋势：${TREND_LABEL[d?.trend_regime ?? ''] ?? '—'}<br/>已实现波动率：${fmt(d?.realized_vol)}`;
      },
    },
    legend: { show: false },
    grid: { top: 16, bottom: 56, left: 56, right: 24, containLabel: true },
    xAxis: {
      type: 'category' as const,
      data: days.map((d) => d.trade_date),
      axisLabel: { color: color.textFaint, fontSize: 10, rotate: 40, interval: Math.ceil(days.length / 14), fontFamily: font.mono },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
    },
    yAxis: valueAxis('已实现波动率'),
    series: [
      {
        type: 'bar' as const,
        barWidth: '92%',
        data: days.map((d) => ({
          value: d.realized_vol ?? 0,
          itemStyle: { color: VOL_COLOR[d.vol_regime ?? ''] ?? color.textFaint, opacity: 0.85 },
        })),
        z: 1,
      },
      {
        type: 'line' as const,
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 2, color: color.accent },
        data: days.map((d) => d.realized_vol ?? null),
        z: 2,
      },
    ],
  });

  return (
    <div className="view">
      <ViewHeader title="回测" subtitle="单因子在 6×6 买入-卖出时点组合上的收益与 IC 表现" />

      <Callout
        what={
          <>
            回测模块展示单因子在各买入-卖出时点对（6×6 组合）的表现。热力图行为买入时点、列为卖出时点，
            颜色表示<Term tip="按因子选出头部标的相对全市场的超额收益">超额收益</Term>或
            <Term tip="排序信息系数：因子值排名与未来收益排名的相关性，衡量预测力">IC</Term> 强度。
          </>
        }
        read={[
          <>热力图<strong style={{ color: color.good }}>绿</strong>为正、<strong style={{ color: color.bad }}>红</strong>为负，颜色越深绝对值越大；用顶部按钮切换 top10/5/1% 分位。</>,
          <>IC 时序折线反映预测力的时间稳定性；分期 RankIC 柱状图按半年段拆分，验证因子在不同时段是否一致。</>,
          <><Term tip="因子收敛信息比率：IC 均值除以 IC 标准差，衡量预测力的稳定性，越高越好">ICIR</Term> 与 IC 汇总表给出各时点组合的完整统计量。</>,
        ]}
      />

      <div style={{ display: 'flex', gap: 16, marginBottom: 20, alignItems: 'center', flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: 12, color: color.textMuted }}>因子</span>
          <select
            className="input"
            style={{ width: 'auto', padding: '6px 10px' }}
            value={selectedFactor}
            onChange={(e) => setSelectedFactor(e.target.value)}
          >
            {factorIds.map((id) => <option key={id} value={id}>{id}</option>)}
          </select>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: 12, color: color.textMuted }}>分位</span>
          <Segmented
            value={quantile}
            onChange={setQuantile}
            options={(Object.keys(QLABEL) as Quantile[]).map((q) => ({ key: q, label: QLABEL[q] }))}
          />
        </div>
      </div>

      {!fd ? <Empty /> : (
        <>
          <div className="grid grid-3" style={{ marginBottom: 20 }}>
            <Stat label="RankIC 均值" value={fmt(fd.overall?.rank_ic_mean)} mono tone="accent" />
            <Stat label="ICIR 均值" value={fmt(fd.overall?.icir_mean)} mono />
            <Stat label="|IC| 均值" value={fmt(fd.overall?.abs_ic_mean)} mono />
          </div>

          <div className="grid grid-2" style={{ marginBottom: 16 }}>
            <Card title={`收益热力图（${QLABEL[quantile]}）`} pad>
              {fd.heatmaps?.[quantile] ? (
                <ReactECharts option={heatmapOption('超额收益 (%)', fd.heatmaps[quantile], true)} style={{ height: 270 }} />
              ) : <Empty />}
            </Card>
            <Card title="IC 热力图" pad>
              {fd.heatmaps?.ic ? (
                <ReactECharts option={heatmapOption('RankIC', fd.heatmaps.ic, false)} style={{ height: 270 }} />
              ) : <Empty />}
            </Card>
          </div>

          <div className="grid" style={{ gridTemplateColumns: '2fr 1fr', marginBottom: 16 }}>
            <Card title="IC 时序" pad>
              {(fd.ic_timeseries_repr?.length ?? 0) > 0 ? (
                <ReactECharts option={icTimeseriesOption()} style={{ height: 210 }} />
              ) : <Empty />}
            </Card>
            <Card title="分期 RankIC" pad>
              {fd.period_ic ? <ReactECharts option={periodIcOption()} style={{ height: 210 }} /> : <Empty />}
            </Card>
          </div>

          <Card title="IC 汇总表" pad={false}>
            <div style={{ overflowX: 'auto' }}>
              <table className="tbl">
                <thead>
                  <tr>
                    {['买入', '卖出', 'RankIC', 'PearsonIC', 'ICIR', 'IC 正比', '|IC| 均值', 'IC t-stat', 'N'].map((h) => (
                      <th key={h} style={{ textAlign: 'right' }}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {(fd.ic_table ?? []).map((row, i) => (
                    <tr key={i}>
                      <td className="mono" style={{ textAlign: 'right', color: color.textMuted }}>{row.buy_time}</td>
                      <td className="mono" style={{ textAlign: 'right', color: color.textMuted }}>{row.sell_time}</td>
                      <td style={{ textAlign: 'right' }}><Num v={row.rank_ic} /></td>
                      <td className="mono" style={{ textAlign: 'right' }}>{fmt(row.pearson_ic)}</td>
                      <td className="mono" style={{ textAlign: 'right' }}>{fmt(row.icir)}</td>
                      <td className="mono" style={{ textAlign: 'right' }}>{fmtPct(row.ic_positive_ratio, 1)}</td>
                      <td className="mono" style={{ textAlign: 'right' }}>{fmt(row.abs_ic_mean)}</td>
                      <td className="mono" style={{ textAlign: 'right' }}>{fmt(row.ic_tstat, 3)}</td>
                      <td className="mono" style={{ textAlign: 'right', color: color.textFaint }}>{row.n_periods}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}

      {/* 市场状态时间线 */}
      <Card title="市场状态时间线" hint="波动 / 趋势 regime + 已实现波动率" pad style={{ marginTop: 16 }}>
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 10 }}>
          读图：柱体高度为每日已实现波动率，颜色表示<Term tip="按已实现波动率高低将交易日划分为高波动 / 低波动两类">波动 regime</Term>（红=高波动、绿=低波动）；蓝线为波动率走势。用于判断回测区间所处的市场环境。
        </div>
        {days.length > 0 ? (
          <>
            <ReactECharts option={regimeOption} style={{ height: 220 }} />
            <div style={{ display: 'flex', gap: 14, marginTop: 8, fontSize: 11.5, color: color.textMuted, flexWrap: 'wrap' }}>
              <span><span style={{ color: color.bad }}>■</span> 高波动</span>
              <span><span style={{ color: color.good }}>■</span> 低波动</span>
              <span style={{ color: color.textFaint }}>趋势 regime（上行 / 下行 / 震荡）见悬停提示</span>
            </div>
          </>
        ) : (
          <Empty msg="该运行无市场状态数据" />
        )}
      </Card>
    </div>
  );
};

export default Backtest;
