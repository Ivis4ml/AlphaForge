import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getExp1, getExp2, getExp3, getExp4 } from '../api';
import type { Exp1, Exp2, Exp3, Exp4 } from '../types';
import LoadingSpinner from '../components/LoadingSpinner';
import { Callout, Stat, Card, Term, Empty, ViewHeader, Num, Segmented } from '../components/ui';
import { color, font, fmt, fmtPct, llmLabel } from '../theme';
import { baseOption, categoryAxis, valueAxis, legendStyle, tooltipStyle, horizontalBarOption, barChartHeight } from '../chart';

interface Props { runId: string }
type Tab = 'exp1' | 'exp2' | 'exp3' | 'exp4';

const TABS: { key: Tab; label: string }[] = [
  { key: 'exp1', label: 'Exp1 · LLM 改进' },
  { key: 'exp2', label: 'Exp2 · 动态退出' },
  { key: 'exp3', label: 'Exp3 · 多因子' },
  { key: 'exp4', label: 'Exp4 · 题材情绪' },
];

const Experiments: React.FC<Props> = ({ runId }) => {
  const [tab, setTab] = useState<Tab>('exp1');
  const [exp1, setExp1] = useState<Exp1 | null>(null);
  const [exp2, setExp2] = useState<Exp2 | null>(null);
  const [exp3, setExp3] = useState<Exp3 | null>(null);
  const [exp4, setExp4] = useState<Exp4 | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    Promise.all([getExp1(runId), getExp2(runId), getExp3(runId), getExp4(runId)]).then(([e1, e2, e3, e4]) => {
      setExp1(e1); setExp2(e2); setExp3(e3); setExp4(e4);
      setLoading(false);
    });
  }, [runId]);

  if (loading) return <div className="view"><LoadingSpinner /></div>;

  return (
    <div className="view">
      <ViewHeader title="四实验" subtitle="围绕四个研究假设的对照实验" />

      <Callout
        what="四实验验证四个研究假设：Exp1 用无数据反馈的 LLM 改进因子公式；Exp2 对比动态止盈止损与固定时点退出；Exp3 测试多因子组合的增量 IC；Exp4 分析题材情绪时序与 scaling 曲线（依赖新闻爬虫数据）。"
        read={[
          <>用上方标签页切换四个实验；每个实验内含对应的对比图与明细表。</>,
          <>条形与数值统一遵循<strong style={{ color: color.good }}>绿增</strong>/<strong style={{ color: color.bad }}>红减</strong>的发散配色。</>,
        ]}
      />

      <div style={{ marginBottom: 22 }}>
        <Segmented value={tab} onChange={setTab} options={TABS.map((t) => ({ key: t.key, label: t.label }))} />
      </div>

      {tab === 'exp1' && <Exp1Tab data={exp1} />}
      {tab === 'exp2' && <Exp2Tab data={exp2} />}
      {tab === 'exp3' && <Exp3Tab data={exp3} />}
      {tab === 'exp4' && <Exp4Tab data={exp4} />}
    </div>
  );
};

/* ---------- Exp1 ---------- */
const Exp1Tab: React.FC<{ data: Exp1 | null }> = ({ data }) => {
  if (!data) return <Empty />;
  const periods = data.periods ?? [];
  const first5 = (data.results ?? []).slice(0, 5);
  const barData = first5.map((r) => {
    const best = (r.variants ?? []).reduce<{ delta: number }>((acc, v) => {
      const avg = periods.reduce((s, p) => s + (v.delta_full?.[p] ?? 0), 0) / Math.max(periods.length, 1);
      return avg > acc.delta ? { delta: avg } : acc;
    }, { delta: -Infinity });
    return { name: r.factor_id, delta: best.delta === -Infinity ? 0 : best.delta };
  });

  const barOption = horizontalBarOption({
    items: barData.map((d) => ({ name: d.name, value: d.delta })),
    xName: 'ΔIC（均值）',
    digits: 4,
    leftMargin: 170,
    labelMax: 20,
  });

  // 分期 IC 分组柱：每个因子在各分期的 before_ic（横向、分组）
  const periodColors = [color.accent, color.good, color.warn];
  const factorsForPeriod = (data.results ?? []).slice(0, 8);
  const periodGrouped = baseOption({
    tooltip: { trigger: 'axis' as const, axisPointer: { type: 'shadow' as const }, ...tooltipStyle },
    legend: { ...legendStyle, top: 0, data: periods },
    grid: { top: 30, bottom: 36, left: 170, right: 40, containLabel: true },
    xAxis: valueAxis('改进前 IC'),
    yAxis: {
      type: 'category' as const,
      data: factorsForPeriod.map((r) => r.factor_id).reverse(),
      axisLabel: {
        color: color.textMuted, fontSize: 11.5, fontFamily: font.mono, interval: 0,
        formatter: (s: string) => (s.length > 20 ? s.slice(0, 19) + '…' : s),
      },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
    },
    series: periods.map((p, pi) => ({
      name: p,
      type: 'bar' as const,
      barMaxWidth: 10,
      itemStyle: { color: periodColors[pi % periodColors.length], borderRadius: [0, 4, 4, 0] },
      data: factorsForPeriod.map((r) => r.before_ic?.[p] ?? null).reverse(),
    })),
  });

  return (
    <div>
      <div style={{ marginBottom: 14, fontSize: 12.5, color: color.textMuted }}>
        协议：{data.protocol} · 推理 {llmLabel(data.provider)} · IC 阈值 {data.ic_threshold} · 入选 {data.n_selected}
      </div>
      <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 14 }}>
        读图：每根横条为对应因子改进后“最优变体”的三段平均 ΔIC，向右（绿）为提升、向左（红）为下降；条末数字即 ΔIC 数值。
      </div>
      <Card title="最优变体 ΔIC（前 5 因子）" pad style={{ marginBottom: 16 }}>
        <ReactECharts option={barOption} style={{ height: barChartHeight(barData.length) }} />
      </Card>
      <Card title="分期 IC 分组柱" hint="各因子在不同分期的改进前 IC" pad style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 10 }}>
          读图：同一因子的多根彩色横条代表它在 {periods.join(' / ')} 各时段的 IC；条长越接近说明该因子跨期越稳定。
        </div>
        {factorsForPeriod.length > 0 ? (
          <ReactECharts option={periodGrouped} style={{ height: barChartHeight(factorsForPeriod.length, 38, 60) }} />
        ) : <Empty />}
      </Card>
      <div className="grid" style={{ gridTemplateColumns: '1fr' }}>
        <Card title="改进前后 ΔIC 明细" hint="按三段分期" pad={false}>
          <div style={{ overflowX: 'auto' }}>
            <table className="tbl">
              <thead>
                <tr>
                  <th>因子</th><th>变体</th>
                  {periods.map((p) => <th key={p} style={{ textAlign: 'right' }}>ΔIC {p}</th>)}
                </tr>
              </thead>
              <tbody>
                {(data.results ?? []).flatMap((r) =>
                  (r.variants ?? []).map((v, vi) => (
                    <tr key={`${r.factor_id}-${vi}`}>
                      <td className="mono" style={{ color: color.accent }}>{vi === 0 ? r.factor_id : ''}</td>
                      <td className="mono" style={{ fontSize: 10.5, color: color.textMuted }}>{v.candidate_id}</td>
                      {periods.map((p) => (
                        <td key={p} style={{ textAlign: 'right' }}><Num v={v.delta_full?.[p] ?? null} pct /></td>
                      ))}
                    </tr>
                  )),
                )}
              </tbody>
            </table>
          </div>
        </Card>
      </div>
    </div>
  );
};

/* ---------- Exp2 ---------- */
const Exp2Tab: React.FC<{ data: Exp2 | null }> = ({ data }) => {
  const validRows = (data?.comparison ?? []).filter((r) => r.fixed_mean_return != null);
  const factorIds = [...new Set(validRows.map((r) => r.factor_id))];
  const [selFactor, setSelFactor] = useState('');
  const active = selFactor || factorIds[0] || '';

  if (!data) return <Empty />;
  const rows = validRows.filter((r) => r.factor_id === active);
  const pieRow = rows[0];

  const pieOption = pieRow?.rule_mix
    ? {
        backgroundColor: 'transparent',
        tooltip: { trigger: 'item' as const, ...tooltipStyle },
        legend: { ...legendStyle, bottom: 0 },
        series: [{
          type: 'pie' as const, radius: ['42%', '68%'], center: ['50%', '44%'],
          itemStyle: { borderColor: color.surface2, borderWidth: 2 },
          label: { color: color.textMuted, fontSize: 11 },
          data: [
            { value: pieRow.rule_mix.time_stop, name: '时间止损', itemStyle: { color: color.accent } },
            { value: pieRow.rule_mix.take_profit, name: '止盈', itemStyle: { color: color.good } },
            { value: pieRow.rule_mix.stop_loss, name: '止损', itemStyle: { color: color.bad } },
          ],
        }],
      }
    : {};

  return (
    <div>
      <div style={{ marginBottom: 12, fontSize: 12.5, color: color.textMuted }}>
        买入时点 {data.buy_time} · 基准卖出 {data.baseline_sell_time}
      </div>
      <div style={{ marginBottom: 14, display: 'flex', alignItems: 'center', gap: 8 }}>
        <span style={{ fontSize: 12, color: color.textMuted }}>因子</span>
        <select className="input" style={{ width: 'auto', padding: '6px 10px' }} value={active} onChange={(e) => setSelFactor(e.target.value)}>
          {factorIds.map((f) => <option key={f} value={f}>{f}</option>)}
        </select>
      </div>
      <div className="grid" style={{ gridTemplateColumns: 'minmax(0,1fr) 280px' }}>
        <Card title="动态 vs 固定退出收益" hint="按分位" pad={false}>
          <table className="tbl">
            <thead>
              <tr>
                {['分位', '固定收益', '动态收益', '动态 Sharpe', 'Δ'].map((h) => (
                  <th key={h} style={{ textAlign: 'right' }}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 ? (
                <tr><td colSpan={5}><Empty /></td></tr>
              ) : rows.map((r, i) => (
                <tr key={i}>
                  <td style={{ textAlign: 'right', color: color.accent }}>top {(r.top_quantile * 100).toFixed(0)}%</td>
                  <td className="mono" style={{ textAlign: 'right' }}>{fmtPct(r.fixed_mean_return)}</td>
                  <td className="mono" style={{ textAlign: 'right' }}>{fmtPct(r.dynamic_mean_return)}</td>
                  <td className="mono" style={{ textAlign: 'right' }}>{fmt(r.dynamic_sharpe, 3)}</td>
                  <td style={{ textAlign: 'right' }}><Num v={r.delta} pct signed /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        {pieRow?.rule_mix && (
          <Card title="触发规则占比" hint="top10%" pad>
            <ReactECharts option={pieOption} style={{ height: 220 }} />
          </Card>
        )}
      </div>
    </div>
  );
};

/* ---------- Exp3 ---------- */
const Exp3Tab: React.FC<{ data: Exp3 | null }> = ({ data }) => {
  if (!data) return <Empty />;

  const loo = data.leave_one_out ?? [];
  const looRev = [...loo].reverse();
  // 留一法：移除某因子后 IC 下降（delta<0）说明该因子贡献大，用绿色突出贡献
  const looOption = baseOption({
    tooltip: {
      trigger: 'axis' as const,
      axisPointer: { type: 'shadow' as const },
      ...tooltipStyle,
      formatter: (ps: { dataIndex: number }[]) => {
        const r = looRev[ps[0]?.dataIndex ?? 0];
        return `移除 <b>${r?.removed}</b><br/>ΔIC vs 全集：${fmt(r?.delta_vs_full)}`;
      },
    },
    grid: { top: 12, bottom: 36, left: 180, right: 56, containLabel: true },
    xAxis: valueAxis('ΔIC vs 全集'),
    yAxis: {
      type: 'category' as const,
      data: looRev.map((r) => r.removed),
      axisLabel: {
        color: color.textMuted, fontSize: 11.5, fontFamily: font.mono, interval: 0,
        formatter: (s: string) => (s.length > 20 ? s.slice(0, 19) + '…' : s),
      },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
    },
    series: [{
      type: 'bar' as const,
      barMaxWidth: 22,
      label: {
        show: true, position: 'right' as const, color: color.textMuted, fontSize: 11,
        fontFamily: font.mono, formatter: (p: { value: number | null }) => fmt(p.value),
      },
      data: looRev.map((r) => ({
        value: r.delta_vs_full,
        itemStyle: { color: r.delta_vs_full == null ? color.textFaint : r.delta_vs_full < 0 ? color.good : color.bad, borderRadius: [0, 5, 5, 0] },
      })),
    }],
  });

  const fc = data.full_combined_ic;
  const mc = data.marginal_contribution;

  return (
    <div className="grid grid-2">
      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        <Card title="全集合并 IC" pad>
          <div className="grid grid-2" style={{ gap: 10 }}>
            <Stat label="RankIC" value={fmt(fc?.rank_ic)} mono tone="accent" />
            <Stat label="ICIR" value={fmt(fc?.icir)} mono />
            <Stat label="IC 正比" value={fmtPct(fc?.ic_positive_ratio, 1)} mono />
            <Stat label="IC t-stat" value={fmt(fc?.ic_tstat, 3)} mono />
          </div>
        </Card>
        {mc && (
          <Card title="边际贡献" hint={mc.new_factor} pad>
            {([
              ['原始 RankIC', mc.raw_rank_ic],
              ['残差 RankIC', mc.residual_rank_ic],
              ['残差增量', mc.increment ?? null],
              ['残差 ICIR', mc.residual_icir],
            ] as [string, number | null][]).map(([k, v]) => (
              <div key={k} style={{ display: 'flex', justifyContent: 'space-between', padding: '7px 0', borderBottom: `1px solid ${color.border}`, fontSize: 12.5 }}>
                <span style={{ color: color.textMuted }}>{k}</span>
                <span className="mono" style={{ color: color.text }}>{fmt(v)}</span>
              </div>
            ))}
          </Card>
        )}
      </div>
      <Card title="留一法 ΔIC" hint="绿=移除后下降（贡献大）" pad>
        {loo.length > 0 ? <ReactECharts option={looOption} style={{ height: barChartHeight(loo.length) }} /> : <Empty />}
        {data.theme_diffusion_note && (
          <div style={{ marginTop: 12, fontSize: 11, color: color.textFaint }}>{data.theme_diffusion_note}</div>
        )}
      </Card>
    </div>
  );
};

/* ---------- Exp4 ---------- */
const Exp4Tab: React.FC<{ data: Exp4 | null }> = ({ data }) => {
  const themes = Object.keys(data?.scaling_law?.themes ?? {});
  const [selTheme, setSelTheme] = useState('');
  const active = selTheme || themes[0] || '';

  if (!data) return <Empty />;
  if (!data.available) return <Empty msg="题材情绪数据不可用（需新闻爬虫覆盖）" />;

  const themeData = data.scaling_law?.themes?.[active];
  const lineOption = themeData
    ? {
        backgroundColor: 'transparent',
        tooltip: { trigger: 'axis' as const, ...tooltipStyle },
        legend: { ...legendStyle, top: 0, data: ['新闻数', '情绪强度'] },
        grid: { top: 32, bottom: 50, left: 50, right: 56, containLabel: true },
        xAxis: categoryAxis(themeData.series.dates, 30),
        yAxis: [
          valueAxis('新闻数'),
          { ...valueAxis('情绪'), splitLine: { show: false } },
        ],
        series: [
          { name: '新闻数', type: 'bar' as const, yAxisIndex: 0, data: themeData.series.news_count, itemStyle: { color: 'rgba(60,84,136,0.45)', borderRadius: [3, 3, 0, 0] } },
          { name: '情绪强度', type: 'line' as const, yAxisIndex: 1, data: themeData.series.sentiment_intensity, smooth: true, showSymbol: false, lineStyle: { color: color.warn, width: 2 } },
        ],
      }
    : {};

  return (
    <div>
      <div style={{ display: 'flex', gap: 12, marginBottom: 16, flexWrap: 'wrap' }}>
        {Object.entries(data.theme_summary ?? {}).map(([theme, s]) => (
          <div key={theme} className="card card-pad hoverable" style={{ minWidth: 170 }}>
            <div style={{ fontSize: 13, fontWeight: 600, color: color.accent, marginBottom: 6 }}>{theme}</div>
            <div style={{ fontSize: 11, color: color.textFaint }}>天数 {s.n_days} · 条数 {s.total_news}</div>
            <div style={{ fontSize: 11, color: color.textFaint }}>均强度 {s.avg_intensity?.toFixed(3)}</div>
          </div>
        ))}
      </div>

      {themes.length > 0 && (
        <>
          <div style={{ marginBottom: 14, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 12, color: color.textMuted }}>题材</span>
            <Segmented value={active} onChange={setSelTheme} options={themes.map((t) => ({ key: t, label: t }))} />
          </div>
          <Card title={`情绪时序 · ${active}`} hint={<Term tip="新闻情绪强度与题材热度随时间的变化，用于检验情绪因子的可用性">读图</Term>} pad>
            {themeData ? <ReactECharts option={lineOption} style={{ height: 280 }} /> : <Empty />}
          </Card>
        </>
      )}
      {data.compliance_note && (
        <div style={{ marginTop: 12, fontSize: 11, color: color.textFaint }}>{data.compliance_note}</div>
      )}
    </div>
  );
};

export default Experiments;
