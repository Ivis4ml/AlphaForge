import React, { useEffect, useMemo, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getPortfolio } from '../../api';
import type { Portfolio as PortfolioData, PortfolioDaily } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, MiniStat } from '../../components/ui';
import { color, font, fmtPct, fmt } from '../../theme';
import { tooltipStyle } from '../../chart';

const SCHEME_LABEL: Record<string, string> = { equal: '等权（旧篮子）', rank: 'rank 线性', score: 'score 比例' };

function cumulative(rows: PortfolioDaily[], key: 'gross_return' | 'net_flat' | 'net_realized'): (number | null)[] {
  let acc = 1;
  return rows.map((r) => {
    const v = r[key];
    if (v == null || Number.isNaN(v)) return null;
    acc *= 1 + v;
    return acc - 1;
  });
}

const Portfolio: React.FC<{ runId: string }> = ({ runId }) => {
  const [data, setData] = useState<PortfolioData | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getPortfolio(runId).then((d) => {
      setData(d && !d.error ? d : null);
      setLoading(false);
    });
  }, [runId]);

  // 画收益曲线的方案：优先 rank，回退首个
  const chartScheme = useMemo(() => {
    if (!data) return null;
    return data.by_scheme.rank ?? data.by_scheme[Object.keys(data.by_scheme)[0]];
  }, [data]);

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (!data || !data.comparison?.length) return <div className="artifact-pane"><Empty msg="该运行无组合构建数据" /></div>;

  const rows = data.comparison;
  const equal = rows.find((r) => r.scheme === 'equal');
  const rank = rows.find((r) => r.scheme === 'rank');
  // 取净收益（realized 口径）最高的方案做结论
  const best = [...rows].sort((a, b) => (b.net_realized_mean ?? -1e9) - (a.net_realized_mean ?? -1e9))[0];
  const uplift = (best?.net_realized_mean != null && equal?.net_realized_mean != null)
    ? best.net_realized_mean - equal.net_realized_mean : null;

  // ---- 各方案净收益对比（毛 / net_flat / net_realized 三组横向柱）----
  const cats = rows.map((r) => SCHEME_LABEL[r.scheme] ?? r.scheme);
  const barOption = {
    backgroundColor: 'transparent',
    textStyle: { fontFamily: font.sans },
    tooltip: { trigger: 'axis' as const, axisPointer: { type: 'shadow' as const }, ...tooltipStyle },
    legend: { data: ['毛收益', '净·满额往返', '净·实际换手'], top: 0, textStyle: { color: color.textMuted, fontSize: 11 }, itemWidth: 10, itemHeight: 10 },
    grid: { top: 34, bottom: 24, left: 90, right: 56, containLabel: true },
    xAxis: {
      type: 'value' as const,
      axisLabel: { color: color.textFaint, fontSize: 10, fontFamily: font.mono, formatter: (v: number) => (v * 100).toFixed(2) + '%' },
      axisLine: { show: false },
      splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } },
    },
    yAxis: {
      type: 'category' as const,
      data: cats,
      axisLabel: { color: color.textMuted, fontSize: 11.5, fontFamily: font.sans },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
    },
    series: [
      { name: '毛收益', type: 'bar' as const, barMaxWidth: 12, data: rows.map((r) => r.gross_mean), itemStyle: { color: color.textFaint, borderRadius: [0, 4, 4, 0] } },
      { name: '净·满额往返', type: 'bar' as const, barMaxWidth: 12, data: rows.map((r) => r.net_flat_mean), itemStyle: { color: color.accent, borderRadius: [0, 4, 4, 0] } },
      { name: '净·实际换手', type: 'bar' as const, barMaxWidth: 12, data: rows.map((r) => r.net_realized_mean), itemStyle: { color: color.good, borderRadius: [0, 4, 4, 0] } },
    ],
  };

  // ---- 收益曲线：毛 / net_flat / net_realized 累计（展示成本拖累）----
  const daily = chartScheme?.daily ?? [];
  const dates = daily.map((d) => d.trade_date);
  const cumGross = cumulative(daily, 'gross_return');
  const cumFlat = cumulative(daily, 'net_flat');
  const cumReal = cumulative(daily, 'net_realized');
  const turnoverSeries = daily.map((d) => d.turnover);
  const curveOption = {
    backgroundColor: 'transparent',
    textStyle: { fontFamily: font.sans },
    tooltip: {
      trigger: 'axis' as const, ...tooltipStyle,
      formatter: (ps: { dataIndex: number }[]) => {
        const i = ps[0]?.dataIndex ?? 0;
        const d = daily[i];
        return `${d?.trade_date}<br/>毛 ${fmtPct(cumGross[i])} · 净(满额) ${fmtPct(cumFlat[i])} · 净(实际) ${fmtPct(cumReal[i])}`
          + `<br/>持仓 ${d?.n_holdings} · 当日换手 ${fmt(d?.turnover, 2)}`;
      },
    },
    legend: { data: ['毛收益累计', '净·满额往返', '净·实际换手', '当日换手'], top: 0, textStyle: { color: color.textMuted, fontSize: 11 }, itemWidth: 12, itemHeight: 8 },
    grid: { top: 34, bottom: 44, left: 56, right: 52, containLabel: true },
    xAxis: {
      type: 'category' as const, data: dates,
      axisLabel: { color: color.textFaint, fontSize: 10, rotate: 40, interval: Math.ceil(dates.length / 12), fontFamily: font.mono },
      axisLine: { lineStyle: { color: color.border } }, axisTick: { show: false },
    },
    yAxis: [
      {
        type: 'value' as const, name: '累计收益',
        nameTextStyle: { color: color.textFaint, fontSize: 11, fontFamily: font.sans },
        axisLabel: { color: color.textMuted, fontSize: 10, fontFamily: font.mono, formatter: (v: number) => (v * 100).toFixed(1) + '%' },
        axisLine: { show: false }, splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } },
      },
      {
        type: 'value' as const, name: '换手', min: 0, max: 1,
        nameTextStyle: { color: color.textFaint, fontSize: 11, fontFamily: font.sans },
        axisLabel: { color: color.textFaint, fontSize: 10, fontFamily: font.mono }, axisLine: { show: false }, splitLine: { show: false },
      },
    ],
    series: [
      { name: '毛收益累计', type: 'line' as const, data: cumGross, smooth: true, showSymbol: false, lineStyle: { color: color.textFaint, width: 1.5, type: 'dashed' as const } },
      { name: '净·满额往返', type: 'line' as const, data: cumFlat, smooth: true, showSymbol: false, lineStyle: { color: color.accent, width: 2 } },
      { name: '净·实际换手', type: 'line' as const, data: cumReal, smooth: true, showSymbol: false, lineStyle: { color: color.good, width: 2.4 }, areaStyle: { color: color.goodSoft, opacity: 0.4 } },
      { name: '当日换手', type: 'bar' as const, yAxisIndex: 1, data: turnoverSeries, barMaxWidth: 6, itemStyle: { color: color.borderStrong, opacity: 0.5 } },
    ],
  };

  return (
    <div className="artifact-pane">
      {/* 结论横幅 */}
      <div className="card" style={{ padding: '18px 22px', marginBottom: 16, background: color.goodSoft, borderLeft: `3px solid ${color.good}`, borderTopLeftRadius: 16, borderBottomLeftRadius: 16 }}>
        <div style={{ fontSize: 20, fontWeight: 600, color: color.good, letterSpacing: '-0.01em', lineHeight: 1.3 }}>
          组合构建：score→权重 + 换手惩罚
        </div>
        <div style={{ marginTop: 6, fontSize: 13, color: color.textMuted, lineHeight: 1.6 }}>
          因子 <span className="mono" style={{ color: color.text }}>{data.factor_id ?? data.factor}</span>
          {' '}· 买 <span className="mono" style={{ color: color.text }}>{data.buy_time}</span>
          {' '}卖 <span className="mono" style={{ color: color.text }}>{data.sell_time}</span>
          {' '}· top {(data.top_quantile * 100).toFixed(0)}%
          {uplift != null && (
            <>
              {' '}· 最优方案 <span style={{ color: color.text }}>{SCHEME_LABEL[best.scheme] ?? best.scheme}</span> 较等权篮子净收益
              {' '}<span className="mono" style={{ color: uplift >= 0 ? color.good : color.bad }}>{uplift >= 0 ? '+' : ''}{fmtPct(uplift)}</span>
            </>
          )}
        </div>
      </div>

      {/* 各方案对比表 */}
      <Card title="赋权方案对比" hint="等权 + 净·满额往返 = 旧篮子基线" pad style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 12, lineHeight: 1.6 }}>
          在 top 分位内按三种方式赋权：等权（旧篮子）、rank 线性（高分权重大、抗极端值）、score 比例（保留强弱差异、更集中）。
          净收益分两套成本口径：<span className="mono">满额往返</span>设每个持仓一次完整往返（最保守）；
          <span className="mono">实际换手</span>在买点==卖点时，连续持有的重叠仓位可在同一时刻交叉省去往返，奖励低换手信号。
        </div>
        <div style={{ overflowX: 'auto' }}>
          <table className="data-table dense" style={{ width: '100%', fontSize: 12.5 }}>
            <thead>
              <tr style={{ color: color.textMuted, textAlign: 'right' }}>
                <th style={{ textAlign: 'left' }}>方案</th>
                <th>毛日收益</th><th>净·满额</th><th>净·实际</th><th>净 Sharpe</th><th>平均换手</th><th>有效持仓</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const isBest = r.scheme === best.scheme;
                return (
                  <tr key={r.scheme} style={{ textAlign: 'right', background: isBest ? color.goodSoft : 'transparent' }}>
                    <td style={{ textAlign: 'left', fontWeight: isBest ? 700 : 500, color: color.text }}>{SCHEME_LABEL[r.scheme] ?? r.scheme}</td>
                    <td className="mono" style={{ color: color.textMuted }}>{fmtPct(r.gross_mean)}</td>
                    <td className="mono" style={{ color: color.accent }}>{fmtPct(r.net_flat_mean)}</td>
                    <td className="mono" style={{ color: (r.net_realized_mean ?? 0) >= 0 ? color.good : color.bad, fontWeight: 600 }}>{fmtPct(r.net_realized_mean)}</td>
                    <td className="mono" style={{ color: color.textMuted }}>{fmt(r.net_realized_sharpe, 2)}</td>
                    <td className="mono" style={{ color: color.textMuted }}>{fmt(r.mean_turnover, 2)}</td>
                    <td className="mono" style={{ color: color.textMuted }}>{fmt(r.mean_eff_holdings, 1)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <ReactECharts option={barOption} style={{ height: 180, marginTop: 14 }} />
      </Card>

      {/* 收益曲线 + 换手 */}
      <Card title={`净收益曲线 · ${SCHEME_LABEL[chartScheme?.scheme ?? 'rank'] ?? chartScheme?.scheme}`} hint={`${daily.length} 个交易日`} pad style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 10, lineHeight: 1.6 }}>
          灰虚线为毛收益，蓝实线扣满额往返成本，绿实线扣实际换手成本；三线的间距即交易成本对净收益的拖累。
          底部细柱为当日单边换手（右轴），越高则成本越重。
        </div>
        <div className="grid grid-3" style={{ marginBottom: 12 }}>
          <MiniStat label="净·实际 日均" value={fmtPct(rank?.net_realized_mean ?? best.net_realized_mean)} tone="good" />
          <MiniStat label="平均换手（单边）" value={fmt(chartScheme?.summary?.mean_turnover, 2)} />
          <MiniStat label="平均有效持仓数" value={fmt(chartScheme?.summary?.mean_eff_holdings, 1)} />
        </div>
        {daily.length > 0 ? <ReactECharts option={curveOption} style={{ height: 260 }} /> : <Empty msg="无逐日组合收益" />}
      </Card>

      <div style={{ fontSize: 11.5, color: color.textFaint, lineHeight: 1.6, padding: '4px 4px 0' }}>
        {chartScheme?.cost_caveat ?? data.baseline_note}
        {' '}成本为假设，须纳入敏感性核对，避免成本设定本身成为新的过拟合通道。
      </div>
    </div>
  );
};

export default Portfolio;
