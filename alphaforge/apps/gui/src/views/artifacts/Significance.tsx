import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getSignificance } from '../../api';
import type { Significance as SignificanceData } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, MiniStat } from '../../components/ui';
import { color, font, fmt, fmtSigned } from '../../theme';
import { tooltipStyle } from '../../chart';

// p 值格式化：极小值用科学计数 / 阈值文案。
function fmtP(p: number | null | undefined): string {
  if (p == null || Number.isNaN(p)) return '—';
  if (p < 1e-4) return '<0.0001';
  return p.toFixed(4);
}

// |t| 与 1.96 临界值比较，决定显著性着色。
const CRIT = 1.96;
function tColor(t: number | null | undefined): string {
  if (t == null || Number.isNaN(t)) return color.textFaint;
  return Math.abs(t) >= CRIT ? color.good : color.warn;
}

const Significance: React.FC<{ runId: string }> = ({ runId }) => {
  const [data, setData] = useState<SignificanceData | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getSignificance(runId).then((d) => {
      setData(d && !d.error ? d : null);
      setLoading(false);
    });
  }, [runId]);

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (!data) return <div className="artifact-pane"><Empty msg="该运行无回归显著性数据" /></div>;

  const nw = data.rank_ic_nw;
  const fm = data.fama_macbeth;

  // 结论横幅配色：level 映射到系统语义色。
  const bannerColor: Record<string, string> = { good: color.good, warn: color.warn, bad: color.bad };
  const bannerSoft: Record<string, string> = { good: color.goodSoft, warn: color.warnSoft, bad: color.badSoft };
  const accent = bannerColor[data.level] ?? color.textMuted;
  const accentSoft = bannerSoft[data.level] ?? color.surface2;

  // ---- t 检验对比图：|t_simple| 与 |t_nw| 两根横向柱 + |t|=1.96 参考线 ----
  const absTSimple = nw.t_simple == null ? null : Math.abs(nw.t_simple);
  const absTNw = nw.t_nw == null ? null : Math.abs(nw.t_nw);
  const tBars: { name: string; value: number | null; signedT: number | null }[] = [
    { name: 'NW HAC t', value: absTNw, signedT: nw.t_nw },
    { name: '简单 t', value: absTSimple, signedT: nw.t_simple },
  ];
  const tMax = Math.max(CRIT + 0.6, ...tBars.map((b) => b.value ?? 0)) * 1.08;
  const tCompareOption = {
    backgroundColor: 'transparent',
    textStyle: { fontFamily: font.sans },
    tooltip: {
      trigger: 'axis' as const,
      axisPointer: { type: 'shadow' as const },
      ...tooltipStyle,
      formatter: (ps: { dataIndex: number }[]) => {
        const b = tBars[ps[0]?.dataIndex ?? 0];
        return `${b?.name}<br/>原始 t：${fmt(b?.signedT, 2)}<br/>|t|：${fmt(b?.value, 2)} · 临界 1.96`;
      },
    },
    grid: { top: 16, bottom: 24, left: 96, right: 56, containLabel: true },
    xAxis: {
      type: 'value' as const,
      min: 0,
      max: tMax,
      axisLabel: { color: color.textFaint, fontSize: 10, fontFamily: font.mono },
      axisLine: { show: false },
      splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } },
    },
    yAxis: {
      type: 'category' as const,
      data: tBars.map((b) => b.name),
      axisLabel: { color: color.textMuted, fontSize: 11.5, fontFamily: font.sans },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
    },
    series: [
      {
        type: 'bar' as const,
        barMaxWidth: 18,
        data: tBars.map((b) => ({
          value: b.value,
          itemStyle: { color: tColor(b.signedT), borderRadius: [0, 5, 5, 0] },
        })),
        label: {
          show: true,
          position: 'right' as const,
          color: color.textMuted,
          fontSize: 11,
          fontFamily: font.mono,
          formatter: (p: { value: number | null }) => fmt(p.value, 2),
        },
        markLine: {
          silent: true,
          symbol: 'none',
          lineStyle: { color: color.accent, type: 'dashed' as const, width: 1.5 },
          label: {
            formatter: '|t|=1.96',
            color: color.accent,
            fontSize: 10,
            fontFamily: font.mono,
            position: 'start' as const,
          },
          data: [{ xAxis: CRIT }],
        },
      },
    ],
  };

  // ---- Fama-MacBeth 逐日斜率折线 ----
  const betaSeries = fm.beta_series ?? [];
  const betaOption = {
    backgroundColor: 'transparent',
    textStyle: { fontFamily: font.sans },
    tooltip: {
      trigger: 'axis' as const,
      ...tooltipStyle,
      formatter: (ps: { dataIndex: number }[]) => {
        const d = betaSeries[ps[0]?.dataIndex ?? 0];
        return `${d?.trade_date}<br/>截面斜率 β：${fmtSigned(d?.beta, 5)}`;
      },
    },
    grid: { top: 22, bottom: 48, left: 56, right: 24, containLabel: true },
    xAxis: {
      type: 'category' as const,
      data: betaSeries.map((d) => d.trade_date),
      axisLabel: { color: color.textFaint, fontSize: 10, rotate: 40, interval: betaSeries.length <= 12 ? 0 : Math.ceil(betaSeries.length / 12), fontFamily: font.mono },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value' as const,
      name: '逐日斜率 β',
      nameTextStyle: { color: color.textFaint, fontSize: 11, fontFamily: font.sans },
      axisLabel: { color: color.textMuted, fontSize: 10, fontFamily: font.mono },
      axisLine: { show: false },
      splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } },
    },
    series: [
      {
        name: 'β', type: 'line' as const, data: betaSeries.map((d) => d.beta), smooth: true,
        showSymbol: false, lineStyle: { color: color.accent, width: 2 },
        areaStyle: { color: color.accentSoft, opacity: 0.5 },
        markLine: { silent: true, symbol: 'none', lineStyle: { color: color.borderStrong, type: 'dashed' as const }, data: [{ yAxis: 0 }], label: { show: false } },
      },
    ],
  };

  // ---- IC 分布直方图（剔除 null，约 20 桶，均值处 markLine）----
  const icVals = (data.ic_distribution ?? []).filter((v): v is number => v != null && !Number.isNaN(v));
  const icMean = icVals.length ? icVals.reduce((a, b) => a + b, 0) / icVals.length : null;
  const icPosRatio = icVals.length ? icVals.filter((v) => v > 0).length / icVals.length : null;

  const BINS = 20;
  let histOption: Record<string, unknown> = {};
  if (icVals.length > 0) {
    const lo = Math.min(...icVals);
    const hi = Math.max(...icVals);
    const span = hi - lo || 1;
    const width = span / BINS;
    const counts = new Array<number>(BINS).fill(0);
    icVals.forEach((v) => {
      let idx = Math.floor((v - lo) / width);
      if (idx >= BINS) idx = BINS - 1;
      if (idx < 0) idx = 0;
      counts[idx] += 1;
    });
    const centers = counts.map((_, i) => lo + width * (i + 0.5));
    histOption = {
      backgroundColor: 'transparent',
      textStyle: { fontFamily: font.sans },
      tooltip: {
        trigger: 'axis' as const,
        axisPointer: { type: 'shadow' as const },
        ...tooltipStyle,
        formatter: (ps: { dataIndex: number }[]) => {
          const i = ps[0]?.dataIndex ?? 0;
          const left = lo + width * i;
          const right = left + width;
          return `区间 [${left.toFixed(3)}, ${right.toFixed(3)})<br/>频数：${counts[i]}`;
        },
      },
      grid: { top: 22, bottom: 32, left: 56, right: 24, containLabel: true },
      xAxis: {
        type: 'category' as const,
        data: centers.map((c) => c.toFixed(2)),
        axisLabel: { color: color.textFaint, fontSize: 10, fontFamily: font.mono, rotate: 30, interval: 4 },
        axisLine: { lineStyle: { color: color.border } },
        axisTick: { show: false },
      },
      yAxis: {
        type: 'value' as const,
        name: '频数',
        nameTextStyle: { color: color.textFaint, fontSize: 11, fontFamily: font.sans },
        axisLabel: { color: color.textMuted, fontSize: 10, fontFamily: font.mono },
        axisLine: { show: false },
        splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } },
      },
      series: [
        {
          type: 'bar' as const,
          barWidth: '94%',
          data: centers.map((c, i) => ({
            value: counts[i],
            itemStyle: { color: c >= 0 ? color.good : color.bad, opacity: 0.82, borderRadius: [3, 3, 0, 0] },
          })),
          markLine: icMean == null ? undefined : {
            silent: true,
            symbol: 'none',
            lineStyle: { color: color.accent, type: 'dashed' as const, width: 1.5 },
            label: {
              formatter: `均值 ${icMean.toFixed(3)}`,
              color: color.accent,
              fontSize: 10,
              fontFamily: font.mono,
              position: 'insideEndTop' as const,
            },
            // markLine 落在类目轴上：用最近的桶中心作为定位锚点。
            data: [{ xAxis: Math.min(BINS - 1, Math.max(0, Math.floor((icMean - lo) / width))) }],
          },
        },
      ],
    };
  }

  return (
    <div className="artifact-pane">
      {/* 结论横幅 */}
      <div
        className="card"
        style={{
          padding: '18px 22px',
          marginBottom: 16,
          background: accentSoft,
          borderLeft: `3px solid ${accent}`,
          borderTopLeftRadius: 16,
          borderBottomLeftRadius: 16,
        }}
      >
        <div style={{ fontSize: 22, fontWeight: 600, color: accent, letterSpacing: '-0.01em', lineHeight: 1.3 }}>
          {data.verdict}
        </div>
        <div style={{ marginTop: 6, fontSize: 13, color: color.textMuted }}>
          因子 <span className="mono" style={{ color: color.text }}>{data.factor}</span>
          {' '}· 买入 <span className="mono" style={{ color: color.text }}>{data.buy_time}</span>
          {' '}· 卖出 <span className="mono" style={{ color: color.text }}>{data.sell_time}</span>
        </div>
      </div>

      {/* RankIC：简单 t vs Newey-West t */}
      <Card title="RankIC 的 t 检验：简单 vs Newey-West" hint={`样本 n=${nw.n} · 滞后阶 L=${nw.lag}`} pad style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 12, lineHeight: 1.6 }}>
          RankIC 序列存在自相关，简单 t 检验会高估显著性。Newey-West（HAC）对自相关与异方差作稳健校正，是更诚实的判据。
          下方横向柱给出 |t_simple| 与 |t_nw|，越过 <span className="mono">|t|=1.96</span> 参考线（约 5% 双侧水平）方为显著。
        </div>
        <div className="grid grid-2" style={{ marginBottom: 14 }}>
          <div style={{ background: color.surface2, borderRadius: 12, padding: '12px 14px' }}>
            <div style={{ fontSize: 12, color: color.textMuted, marginBottom: 8 }}>简单 t 检验（不校正自相关）</div>
            <div className="metric-row" style={{ marginTop: 0 }}>
              <span className="metric-chip" style={{ background: 'transparent', padding: 0 }}>
                <span className="mk">t</span>
                <span className="mv" style={{ color: tColor(nw.t_simple), fontSize: 18 }}>{fmt(nw.t_simple, 2)}</span>
              </span>
              <span className="metric-chip"><span className="mk">p</span><span className="mv">{fmtP(nw.p_simple)}</span></span>
              <span className="metric-chip"><span className="mk">SE</span><span className="mv">{fmt(nw.se_simple, 4)}</span></span>
            </div>
          </div>
          <div style={{ background: color.surface2, borderRadius: 12, padding: '12px 14px' }}>
            <div style={{ fontSize: 12, color: color.textMuted, marginBottom: 8 }}>
              Newey-West HAC t <span style={{ color: color.accent }}>（诚实判据）</span>
            </div>
            <div className="metric-row" style={{ marginTop: 0 }}>
              <span className="metric-chip" style={{ background: 'transparent', padding: 0 }}>
                <span className="mk">t</span>
                <span className="mv" style={{ color: tColor(nw.t_nw), fontSize: 18 }}>{fmt(nw.t_nw, 2)}</span>
              </span>
              <span className="metric-chip"><span className="mk">p</span><span className="mv">{fmtP(nw.p_nw)}</span></span>
              <span className="metric-chip"><span className="mk">SE</span><span className="mv">{fmt(nw.se_nw, 4)}</span></span>
            </div>
          </div>
        </div>
        <div style={{ fontSize: 11.5, color: color.textMuted, marginBottom: 4 }}>
          RankIC 均值 <span className="mono" style={{ color: color.text }}>{fmtSigned(nw.mean, 4)}</span>
        </div>
        {tBars.some((b) => b.value != null) ? (
          <>
            <ReactECharts option={tCompareOption} style={{ height: 170 }} />
            <div style={{ display: 'flex', gap: 14, marginTop: 6, fontSize: 11, color: color.textMuted, flexWrap: 'wrap' }}>
              <span><span style={{ color: color.good }}>■</span> |t| ≥ 1.96（显著）</span>
              <span><span style={{ color: color.warn }}>■</span> |t| &lt; 1.96（不显著）</span>
            </div>
          </>
        ) : (
          <Empty msg="无 t 检验数据" />
        )}
      </Card>

      {/* Fama-MacBeth */}
      <Card title="Fama-MacBeth 截面回归" hint={`${fm.n_days} 个交易日 · 滞后阶 L=${fm.lag}`} pad style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 12, lineHeight: 1.6 }}>
          每日对截面作次日收益对标准化因子的回归，得到逐日斜率序列，再对该序列做 Newey-West 检验。
          平均斜率 <span className="mono">mean β</span> 可解释为：因子暴露提高 1 个标准差，对应的次日收益变动。
        </div>
        <div className="grid grid-3" style={{ marginBottom: 14 }}>
          <MiniStat label="平均斜率 β（+1σ 暴露 → 次日收益）" value={fmtSigned(fm.mean_beta, 5)} tone={fm.mean_beta == null ? 'default' : fm.mean_beta >= 0 ? 'good' : 'bad'} />
          <MiniStat label="NW t 值" value={fmt(fm.t_nw, 2)} tone={Math.abs(fm.t_nw ?? 0) >= CRIT ? 'good' : 'default'} />
          <MiniStat label="NW p 值" value={fmtP(fm.p_nw)} />
        </div>
        <div className="metric-row" style={{ marginTop: 0, marginBottom: 12 }}>
          <span className="metric-chip"><span className="mk">简单 t</span><span className="mv">{fmt(fm.t_simple, 2)}</span></span>
          <span className="metric-chip"><span className="mk">平均 R²</span><span className="mv">{fmt(fm.avg_r2, 4)}</span></span>
          <span className="metric-chip"><span className="mk">天数</span><span className="mv">{fm.n_days}</span></span>
        </div>
        {betaSeries.length > 0 ? (
          <ReactECharts option={betaOption} style={{ height: 240 }} />
        ) : (
          <Empty msg="无逐日斜率序列" />
        )}
      </Card>

      {/* IC 分布 */}
      <Card title="IC 分布" hint={`样本 ${icVals.length} 个`} pad style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 10, lineHeight: 1.6 }}>
          逐日 IC 的直方图（约 {BINS} 个分箱）。虚线为样本均值；柱体绿为正区间、红为负区间。
          IC&gt;0 占比为 <span className="mono" style={{ color: icPosRatio != null && icPosRatio >= 0.5 ? color.good : color.bad }}>
            {icPosRatio == null ? '—' : (icPosRatio * 100).toFixed(1) + '%'}
          </span>，
          可与均值方向相互印证。
        </div>
        {icVals.length > 0 ? (
          <ReactECharts option={histOption} style={{ height: 240 }} />
        ) : (
          <Empty msg="无 IC 分布数据" />
        )}
      </Card>

      {/* 方法脚注 */}
      <div style={{ fontSize: 11.5, color: color.textFaint, lineHeight: 1.6, padding: '4px 4px 0', marginTop: 4 }}>
        {data.method_note}
      </div>
    </div>
  );
};

export default Significance;
