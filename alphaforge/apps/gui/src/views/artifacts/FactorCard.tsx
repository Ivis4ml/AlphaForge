// 可交互 artifact：因子卡。
// 展示密封评估（sealed evaluation）下的因子发现结果与多因子组合（Combiner），
// 自取数据：getDiscovery 为主，getSingleFactor 取最优单因子 RankIC 作参照。
import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getDiscovery, getSingleFactor } from '../../api';
import type { Discovery, AlphaCard, Ensemble, SingleFactor, DiscoveryStatus } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, Badge, MiniStat, GateChip } from '../../components/ui';
import { color, font, fmt, fmtSigned, divergeColor, llmLabel } from '../../theme';
import { baseOption, categoryAxis, valueAxis, tooltipStyle } from '../../chart';

interface Props { runId: string }

// 状态 → 徽章配色与中文标签
type Tone = 'good' | 'bad' | 'warn' | 'accent' | 'neutral';
const STATUS_TONE: Record<DiscoveryStatus, Tone> = {
  proposed: 'neutral',
  accepted: 'accent',
  rejected: 'neutral',
  sealed_validated: 'good',
  sealed_failed: 'warn',
};
const STATUS_LABEL: Record<DiscoveryStatus, string> = {
  proposed: '已提出',
  accepted: '已接受',
  rejected: '已拒绝',
  sealed_validated: '封闭验证通过',
  sealed_failed: '封闭验证失败',
};

// 训练 / 验证 / 封闭三段时间窗的小徽章
const WindowChip: React.FC<{ label: string; range?: [string, string] }> = ({ label, range }) => (
  <div
    style={{
      display: 'inline-flex',
      flexDirection: 'column',
      gap: 2,
      padding: '6px 12px',
      borderRadius: 12,
      background: color.surface2,
      minWidth: 0,
    }}
  >
    <span style={{ fontSize: 11, color: color.textMuted }}>{label}</span>
    <span className="mono" style={{ fontSize: 12, color: color.text, whiteSpace: 'nowrap' }}>
      {range ? `${range[0]} → ${range[1]}` : '—'}
    </span>
  </div>
);

const FactorCard: React.FC<Props> = ({ runId }) => {
  const [disc, setDisc] = useState<Discovery | null>(null);
  const [sf, setSf] = useState<SingleFactor | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    Promise.all([getDiscovery(runId), getSingleFactor(runId)]).then(([d, s]) => {
      setDisc(d && !('error' in d) ? d : null);
      setSf(s);
      setLoading(false);
    });
  }, [runId]);

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (!disc) return <div className="artifact-pane"><Empty msg="该运行无因子发现数据" /></div>;

  const cards: AlphaCard[] = disc.alpha_cards ?? [];

  // 优先展示已接受 / 封闭验证通过的卡片；若无，则取 train/val |IC| 最高的前 6 张。
  const primary = cards.filter(
    (c) => c.status === 'accepted' || c.status === 'sealed_validated',
  );
  const absIc = (c: AlphaCard): number =>
    Math.max(Math.abs(c.train_ic ?? 0), Math.abs(c.val_ic ?? 0));
  const fallback = [...cards].sort((a, b) => absIc(b) - absIc(a)).slice(0, 6);
  const shown: AlphaCard[] = primary.length > 0 ? primary : fallback;
  const usingFallback = primary.length === 0 && shown.length > 0;

  // 最优单因子 RankIC 参照（来自 single_factor 排名首位）
  const bestSingleRankIc: number | null = sf?.ranking?.[0]?.rank_ic ?? null;

  const w = disc.windows;
  const sum = disc.summary;
  const ens: Ensemble | null = disc.ensemble ?? null;

  // 单张卡片的 train → val → sealed 三点 IC 走势 sparkline
  const sparklineOption = (c: AlphaCard) => {
    const pts: { name: string; value: number }[] = [];
    if (c.train_ic != null) pts.push({ name: '训练', value: c.train_ic });
    if (c.val_ic != null) pts.push({ name: '验证', value: c.val_ic });
    if (c.sealed_ic != null) pts.push({ name: '封闭', value: c.sealed_ic });
    const m = Math.max(0.02, ...pts.map((p) => Math.abs(p.value))) * 1.2;   // 对称范围使零基准线居中可见
    return baseOption({
      tooltip: {
        trigger: 'axis' as const,
        ...tooltipStyle,
        formatter: (ps: { dataIndex: number }[]) => {
          const p = pts[ps[0]?.dataIndex ?? 0];
          return p ? `${p.name} IC：${fmtSigned(p.value)}` : '';
        },
      },
      grid: { top: 16, bottom: 28, left: 20, right: 24, containLabel: true },
      xAxis: { ...categoryAxis(pts.map((p) => p.name)), boundaryGap: true },
      yAxis: { ...valueAxis(), show: false, min: -m, max: m },
      series: [
        {
          type: 'line' as const,
          data: pts.map((p) => p.value),
          smooth: true,
          symbolSize: 6,
          lineStyle: { color: color.accent, width: 2 },
          itemStyle: { color: color.accent },
          areaStyle: { color: color.accentSoft },
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { color: color.border, type: 'dashed' as const },
            data: [{ yAxis: 0 }],
            label: { show: false },
          },
        },
      ],
    });
  };

  // 组合选择轨迹：每加入一个成分因子的验证段 IC 递增折线
  const trajectoryOption = (e: Ensemble) => {
    const traj = e.selection_trajectory ?? [];
    return baseOption({
      tooltip: {
        trigger: 'axis' as const,
        ...tooltipStyle,
        formatter: (ps: { dataIndex: number }[]) => {
          const t = traj[ps[0]?.dataIndex ?? 0];
          if (!t) return '';
          return `加入 ${t.added_card}<br/>因子数：${t.n_factors}<br/>验证 IC：${fmtSigned(t.val_ic)}`;
        },
      },
      grid: { top: 24, bottom: 36, left: 56, right: 24, containLabel: true },
      xAxis: categoryAxis(traj.map((t) => String(t.n_factors))),
      yAxis: valueAxis('验证 IC'),
      series: [
        {
          type: 'line' as const,
          data: traj.map((t) => t.val_ic),
          smooth: true,
          symbolSize: 7,
          showSymbol: true,
          lineStyle: { color: color.accent, width: 2 },
          itemStyle: { color: color.accent },
          areaStyle: { color: color.accentSoft },
        },
      ],
    });
  };

  // 成分因子的边际验证 IC 横条（着色按正负）
  const marginalBar = (v: number | null): React.ReactNode => {
    const mag = Math.min(Math.abs(v ?? 0) / 0.1, 1); // 以 |IC|=0.1 为满标度
    const tone = (v ?? 0) >= 0 ? color.good : color.bad;
    return (
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, width: 180, flexShrink: 0 }}>
        <div style={{ flex: 1, height: 6, borderRadius: 3, background: color.surface, overflow: 'hidden' }}>
          <div style={{ width: `${mag * 100}%`, height: '100%', background: tone, borderRadius: 3 }} />
        </div>
        <span className="mono" style={{ fontSize: 12, color: tone, minWidth: 56, textAlign: 'right' }}>
          {fmtSigned(v)}
        </span>
      </div>
    );
  };

  return (
    <div className="artifact-pane">
      {/* 头部摘要卡 */}
      <Card title="密封评估发现" hint="provider / LLM / 三段时间窗">
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', marginBottom: 14 }}>
          <Badge tone="neutral">推理 {llmLabel(disc.provider)}</Badge>
          <Badge tone={disc.used_llm ? 'accent' : 'neutral'}>
            {disc.used_llm ? '✓ 使用 LLM' : '✕ 未使用 LLM'}
          </Badge>
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, marginBottom: 16 }}>
          <WindowChip label="训练段" range={w?.train} />
          <WindowChip label="验证段" range={w?.val} />
          <WindowChip label="封闭段" range={w?.sealed} />
        </div>
        <div className="grid grid-3">
          <MiniStat label="试验数" value={sum?.n_trials ?? '—'} />
          <MiniStat label="接受数" value={sum?.n_accepted ?? '—'} tone="accent" />
          <MiniStat label="封闭验证数" value={sum?.primary_metric_sealed_validated ?? '—'} tone="good" />
        </div>
      </Card>

      {/* 发现的因子网格 */}
      <Card
        title="发现的因子"
        hint={usingFallback ? '无接受卡片，按 |IC| 取前 6 张' : '已接受 / 封闭验证通过'}
        style={{ marginTop: 16 }}
      >
        {shown.length === 0 ? (
          <Empty msg="本次未产出可展示的因子卡" />
        ) : (
          <div className="grid grid-2">
            {shown.map((c) => {
              const isLong = c.expected_sign > 0;
              const status = c.status;
              const gate = c.gate;
              return (
                <div
                  key={c.card_id}
                  className="card card-pad"
                  style={{ background: color.surface2, display: 'flex', flexDirection: 'column', gap: 10 }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
                    <span
                      className="mono"
                      style={{ fontSize: 13, color: color.text, wordBreak: 'break-all', lineHeight: 1.5 }}
                    >
                      {c.formula}
                    </span>
                    <Badge tone={STATUS_TONE[status]}>{STATUS_LABEL[status]}</Badge>
                  </div>

                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <Badge tone={isLong ? 'good' : 'bad'}>{isLong ? '↑ 看多' : '↓ 看空'}</Badge>
                    <span style={{ fontSize: 12, color: color.textFaint }}>
                      期望符号 {fmtSigned(c.expected_sign, 0)}
                    </span>
                  </div>

                  <div style={{ fontSize: 12.5, color: color.textMuted, lineHeight: 1.6 }}>
                    <div><span style={{ color: color.textFaint }}>假设：</span>{c.hypothesis}</div>
                    <div style={{ marginTop: 2 }}>
                      <span style={{ color: color.textFaint }}>机制：</span>{c.mechanism}
                    </div>
                  </div>

                  <div>
                    <div style={{ fontSize: 11, color: color.textFaint, marginBottom: 4 }}>
                      训练 → 验证 → 封闭 IC 走势
                    </div>
                    {(c.train_ic != null || c.val_ic != null || c.sealed_ic != null) ? (
                      <ReactECharts option={sparklineOption(c)} style={{ height: 160 }} />
                    ) : (
                      <div style={{ fontSize: 12, color: color.textFaint, padding: '8px 0' }}>无可用 IC</div>
                    )}
                    <div style={{ display: 'flex', gap: 14, fontSize: 11.5, color: color.textMuted, marginTop: 6 }}>
                      <span>训练 <span className="mono" style={{ color: divergeColor(c.train_ic) }}>{fmt(c.train_ic)}</span></span>
                      <span>验证 <span className="mono" style={{ color: divergeColor(c.val_ic) }}>{fmt(c.val_ic)}</span></span>
                      <span>封闭 <span className="mono" style={{ color: divergeColor(c.sealed_ic) }}>{fmt(c.sealed_ic)}</span></span>
                    </div>
                  </div>

                  {gate && (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
                      <GateChip label="不变性" ok={gate.invariant_pass} />
                      <GateChip label="非重复" ok={gate.not_duplicate} />
                      <GateChip label="验证显著" ok={gate.val_significant} />
                      <GateChip label="方向相符" ok={gate.sign_matches} />
                    </div>
                  )}

                  {gate?.reason && (
                    <div style={{ fontSize: 11.5, color: color.textFaint, lineHeight: 1.5 }}>
                      门控说明：{gate.reason}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Card>

      {/* 多因子组合 (Combiner) */}
      <Card title="多因子组合 (Combiner)" hint="贪心前向选择，封闭段评估" style={{ marginTop: 16 }}>
        {ens ? (
          <>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', marginBottom: 14 }}>
              <Badge tone="neutral">方法 {ens.method ?? '—'}</Badge>
              <Badge tone="accent">成分因子 {ens.n_factors ?? ens.constituents?.length ?? 0} 个</Badge>
              {ens.beats_best_single != null && (
                <Badge tone={ens.beats_best_single ? 'good' : 'warn'}>
                  {ens.beats_best_single ? '✓ 组合优于最佳单因子' : '✕ 组合未超越最佳单因子'}
                </Badge>
              )}
            </div>

            <div className="grid grid-3" style={{ marginBottom: 16 }}>
              <MiniStat label="训练 IC" value={fmt(ens.train_ic)} />
              <MiniStat label="验证 IC" value={fmt(ens.val_ic)} tone="accent" />
              <MiniStat label="封闭 IC" value={fmt(ens.sealed_ic)} tone="good" />
            </div>

            {/* 成分因子及其边际验证 IC */}
            {(ens.constituents?.length ?? 0) > 0 && (
              <div style={{ marginBottom: 16 }}>
                <div style={{ fontSize: 12.5, color: color.textMuted, marginBottom: 8 }}>成分因子（边际验证 IC）</div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {(ens.constituents ?? []).map((c) => (
                    <div
                      key={c.card_id}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 12,
                        padding: '8px 12px',
                        borderRadius: 10,
                        background: color.surface2,
                      }}
                    >
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <span
                          className="mono"
                          style={{ fontSize: 12.5, color: color.text, wordBreak: 'break-all' }}
                        >
                          {c.formula}
                        </span>
                        <span style={{ fontSize: 11, color: color.textFaint, marginLeft: 8 }}>
                          {c.expected_sign > 0 ? '↑ 看多' : '↓ 看空'}
                        </span>
                      </div>
                      {marginalBar(c.marginal_val_ic)}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* 选择轨迹折线 */}
            {(ens.selection_trajectory?.length ?? 0) > 0 && (
              <div>
                <div style={{ fontSize: 12.5, color: color.textMuted, marginBottom: 8 }}>
                  选择轨迹：因子数增加时的验证段 IC
                </div>
                <ReactECharts option={trajectoryOption(ens)} style={{ height: 240 }} />
              </div>
            )}

            {ens.best_single_sealed_abs_ic != null && (
              <div style={{ fontSize: 12, color: color.textFaint, marginTop: 10 }}>
                参照：最佳单因子封闭段 |IC| 为 <span className="mono">{fmt(ens.best_single_sealed_abs_ic)}</span>
                {bestSingleRankIc != null && (
                  <>；单因子排名首位 RankIC 为 <span className="mono">{fmtSigned(bestSingleRankIc)}</span></>
                )}
              </div>
            )}
          </>
        ) : (
          <div style={{ fontSize: 13, color: color.textMuted, lineHeight: 1.7 }}>
            本次有正增量的组合不足两个因子，最优结果为单因子。
            {sum?.best_single_sealed_abs_ic != null && (
              <>当前最佳单因子封闭段 |IC| 为 <span className="mono">{fmt(sum.best_single_sealed_abs_ic)}</span>。</>
            )}
          </div>
        )}
      </Card>
    </div>
  );
};

export default FactorCard;
