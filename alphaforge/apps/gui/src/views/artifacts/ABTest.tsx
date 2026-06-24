import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getExp2, getExp1 } from '../../api';
import type { Exp2, Exp2Comparison, Exp1, Exp1Result } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, Badge, MiniStat } from '../../components/ui';
import { color, font, fmt, fmtPct, fmtSigned } from '../../theme';
import { baseOption, valueAxis, tooltipStyle, horizontalBarOption, barChartHeight } from '../../chart';

interface Props { runId: string }

// 分位标签
type Quantile = 0.1 | 0.05 | 0.01;
const QLABEL: Record<string, string> = { '0.1': 'top10%', '0.05': 'top5%', '0.01': 'top1%' };
const QORDER: Quantile[] = [0.1, 0.05, 0.01];

// 对一组 number|null 求均值（忽略 null）；全为 null 时返回 null
function meanOf(values: (number | null)[]): number | null {
  const xs = values.filter((v): v is number => v != null && !Number.isNaN(v));
  if (xs.length === 0) return null;
  return xs.reduce((a, b) => a + b, 0) / xs.length;
}

// 从 exp1 单个 base 因子计算「最优变体 ΔIC」及其公式
function bestVariant(r: Exp1Result): { delta: number | null; formula: string } {
  let best: { delta: number | null; formula: string } = { delta: null, formula: '' };
  (r.variants ?? []).forEach((v) => {
    const m = meanOf(Object.values(v.delta_full ?? {}));
    if (m == null) return;
    if (best.delta == null || m > best.delta) {
      best = { delta: m, formula: v.formula ?? v.candidate_id };
    }
  });
  return best;
}

// 退出参数说明（从 exit_params 提取，字段类型未知，逐项判类型）
function exitRuleText(params: Record<string, unknown> | undefined): string {
  if (!params) return '动态卖出规则参数缺失。';
  const tp = typeof params.take_profit === 'number' ? (params.take_profit * 100).toFixed(1) + '%' : '—';
  const sl = typeof params.stop_loss === 'number' ? (params.stop_loss * 100).toFixed(1) + '%' : '—';
  const maxHold = typeof params.max_hold_time === 'string' ? params.max_hold_time : '—';
  return `止盈阈值 ${tp}、止损阈值 ${sl}、最迟持有至 ${maxHold} 强制平仓。`;
}

const ABTest: React.FC<Props> = ({ runId }) => {
  const [exp2, setExp2] = useState<Exp2 | null>(null);
  const [exp1, setExp1] = useState<Exp1 | null>(null);
  const [loading, setLoading] = useState(true);
  const [quantile, setQuantile] = useState<Quantile>(0.1);

  useEffect(() => {
    setLoading(true);
    Promise.all([getExp2(runId), getExp1(runId)]).then(([d2, d1]) => {
      const valid2 = d2 && !('error' in (d2 as unknown as Record<string, unknown>)) ? d2 : null;
      const valid1 = d1 && !('error' in (d1 as unknown as Record<string, unknown>)) ? d1 : null;
      setExp2(valid2);
      setExp1(valid1);
      setLoading(false);
    });
  }, [runId]);

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;

  // ---- 主对照：固定卖出(A) vs 动态卖出(B) ----
  const comparison: Exp2Comparison[] = exp2?.comparison ?? [];
  // 仅取当前分位的行，去重（同一 factor_id 在同一分位只保留一条）
  const seen = new Set<string>();
  const rows: Exp2Comparison[] = comparison
    .filter((c) => Math.abs((c.top_quantile ?? 0) - quantile) < 1e-9)
    .filter((c) => {
      if (seen.has(c.factor_id)) return false;
      seen.add(c.factor_id);
      return true;
    });

  // 分组横向柱状图：y=因子，A=固定收益(中性) / B=动态收益(强调色)，数值以百分比展示
  const groupedOption = () => {
    const rev = [...rows].reverse(); // ECharts y 轴自下而上，反转使首项在顶
    const toPct = (v: number | null) => (v == null ? null : parseFloat((v * 100).toFixed(2)));
    return baseOption({
      tooltip: {
        trigger: 'axis' as const,
        axisPointer: { type: 'shadow' as const },
        ...tooltipStyle,
        formatter: (ps: { dataIndex: number }[]) => {
          const r = rev[ps[0]?.dataIndex ?? 0];
          if (!r) return '';
          return (
            `<b>${r.factor_id}</b>　${QLABEL[String(quantile)]}<br/>` +
            `固定卖出(A)：${fmtPct(r.fixed_mean_return, 2)}<br/>` +
            `动态卖出(B)：${fmtPct(r.dynamic_mean_return, 2)}<br/>` +
            `差值 Δ：${fmtSigned(r.delta, 4)}　夏普(B)：${fmt(r.dynamic_sharpe, 2)}`
          );
        },
      },
      legend: {
        data: ['固定卖出(A)', '动态卖出(B)'],
        textStyle: { color: color.textMuted, fontSize: 11.5, fontFamily: font.sans },
        top: 0,
        right: 4,
        itemWidth: 12,
        itemHeight: 8,
        itemGap: 16,
      },
      grid: { top: 40, bottom: 40, left: 168, right: 64, containLabel: true },
      xAxis: valueAxis('收益 (%)'),
      yAxis: {
        type: 'category' as const,
        data: rev.map((r) => r.factor_id),
        axisLabel: {
          color: color.textMuted,
          fontSize: 11.5,
          fontFamily: font.mono,
          interval: 0,
          margin: 12,
          formatter: (s: string) => (s.length > 18 ? s.slice(0, 17) + '…' : s),
        },
        axisLine: { lineStyle: { color: color.border } },
        axisTick: { show: false },
      },
      series: [
        {
          name: '固定卖出(A)',
          type: 'bar' as const,
          barGap: '10%',
          barMaxWidth: 14,
          data: rev.map((r) => toPct(r.fixed_mean_return)),
          itemStyle: { color: color.textMuted, borderRadius: [0, 4, 4, 0] as const },
        },
        {
          name: '动态卖出(B)',
          type: 'bar' as const,
          barMaxWidth: 14,
          data: rev.map((r) => toPct(r.dynamic_mean_return)),
          itemStyle: { color: color.accent, borderRadius: [0, 4, 4, 0] as const },
        },
      ],
    });
  };

  // ---- 次图：最优变体 ΔIC（前 5 因子）----
  const top5: Exp1Result[] = (exp1?.results ?? []).slice(0, 5);
  const icItems = top5
    .map((r) => {
      const b = bestVariant(r);
      return { name: r.factor_id, value: b.delta, full: b.formula };
    })
    .filter((it) => it.value != null);

  // ---- 主对照整体统计 ----
  const winB = rows.filter((r) => (r.delta ?? 0) > 0).length;
  const winA = rows.length - winB;

  return (
    <div className="artifact-pane">
      <div style={{ marginBottom: 16 }}>
        <h2 style={{ fontSize: 18, fontWeight: 600, color: color.text, margin: '0 0 6px', letterSpacing: '-0.01em' }}>
          AB 回测：固定卖出与动态卖出对照
        </h2>
        <div style={{ fontSize: 13, color: color.textMuted, lineHeight: 1.6 }}>
          对每个因子在同一买入时点下比较两种平仓方案：
          <b style={{ color: color.text }}> 方案 A（固定时间卖出）</b> 在基准卖出时点统一平仓；
          <b style={{ color: color.text }}> 方案 B（动态卖出）</b> 按 ExitScore 时间止盈与止损规则提前退出。
          <span style={{ color: color.textFaint }}> 规则：{exitRuleText(exp2?.exit_params)}</span>
        </div>
      </div>

      {/* 主对照 */}
      {rows.length === 0 ? (
        <Card title="固定卖出(A) vs 动态卖出(B)" pad>
          <Empty msg="该运行缺少有效的 exp2 成对对照数据" />
        </Card>
      ) : (
        <Card
          title="固定卖出(A) vs 动态卖出(B)"
          hint="横向分组柱：中性色为固定卖出，蓝色为动态卖出"
          pad
          right={
            <div className="segmented">
              {QORDER.map((q) => (
                <button
                  key={q}
                  className={`seg ${quantile === q ? 'active' : ''}`}
                  onClick={() => setQuantile(q)}
                >
                  {QLABEL[String(q)]}
                </button>
              ))}
            </div>
          }
        >
          <div className="grid grid-3" style={{ marginBottom: 14 }}>
            <MiniStat label="对照因子数" value={rows.length} />
            <MiniStat label="动态更优 (B)" value={winB} tone={winB > 0 ? 'good' : 'default'} />
            <MiniStat label="固定更优 (A)" value={winA} tone={winA > 0 ? 'bad' : 'default'} />
          </div>

          <ReactECharts
            option={groupedOption()}
            style={{ height: Math.max(220, rows.length * 36 + 80) }}
          />

          {/* 逐因子说明列表：差值 + 赢家 + 规则构成 */}
          <div style={{ marginTop: 14, display: 'flex', flexDirection: 'column', gap: 8 }}>
            {rows.map((r) => {
              const bWins = (r.delta ?? 0) > 0;
              const mix = r.rule_mix;
              return (
                <div
                  key={r.factor_id}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 12,
                    padding: '10px 14px',
                    background: color.surface2,
                    borderRadius: 12,
                  }}
                >
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div className="mono" style={{ fontSize: 13, color: color.text, fontWeight: 600, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      {r.kind === 'combo' && (
                        <span style={{ fontSize: 10, fontWeight: 600, color: color.good, background: color.goodSoft, borderRadius: 5, padding: '1px 6px' }}>
                          {r.src || 'GRPO'} 组合{r.op && r.op !== 'linear' ? `·${r.op}` : ''}
                        </span>
                      )}
                      {r.factor_id}
                    </div>
                    <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 2 }}>
                      A {fmtPct(r.fixed_mean_return, 2)} <span style={{ color: color.textMuted }}>→</span> B {fmtPct(r.dynamic_mean_return, 2)}
                      {mix && (
                        <span style={{ marginLeft: 10 }}>
                          退出构成：时间止盈 {fmtPct(mix.time_stop, 1)} · 止盈 {fmtPct(mix.take_profit, 1)} · 止损 {fmtPct(mix.stop_loss, 1)}
                        </span>
                      )}
                    </div>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                    <span
                      className="mono"
                      style={{ fontSize: 12.5, color: bWins ? color.good : color.bad, minWidth: 78, textAlign: 'right' }}
                    >
                      Δ {fmtSigned(r.delta, 4)}
                    </span>
                    <Badge tone={bWins ? 'good' : 'neutral'}>{bWins ? '✓ 动态更优' : '固定更优'}</Badge>
                  </div>
                </div>
              );
            })}
          </div>
        </Card>
      )}

      {/* 次图：最优变体 ΔIC */}
      <Card
        title="最优变体 ΔIC（前 5 因子）"
        hint="每个基础因子在其改进变体中取 ΔIC 均值的最大者"
        pad
        style={{ marginTop: 16 }}
      >
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 10, lineHeight: 1.6 }}>
          ΔIC 为改进后 IC 减改进前 IC（对各评估期取均值）。正值（绿）表示该变体提升了预测力，负值（红）表示削弱；
          悬停可查看取得最优 ΔIC 的变体公式。
        </div>
        {icItems.length === 0 ? (
          <Empty msg="该运行缺少有效的 exp1 变体改进数据" />
        ) : (
          <ReactECharts
            option={horizontalBarOption({ items: icItems, xName: 'ΔIC', digits: 4, leftMargin: 168, labelMax: 18 })}
            style={{ height: barChartHeight(icItems.length, 40, 72) }}
          />
        )}
      </Card>
    </div>
  );
};

export default ABTest;
