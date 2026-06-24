import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getDiscovery } from '../api';
import type { Discovery, DiscoveryTrial, AlphaCard, DiscoveryStatus } from '../types';
import LoadingSpinner from '../components/LoadingSpinner';
import type { Ensemble } from '../types';
import { Callout, Stat, Card, Badge, MiniStat, GateChip, Term, Empty, ArtifactError, ViewHeader, Num } from '../components/ui';
import CritiqueCard from '../components/CritiqueCard';
import { color, font, fmt, llmLabel } from '../theme';
import { tooltipStyle, valueAxis } from '../chart';

interface Props { runId: string }

const STATUS_LABEL: Record<DiscoveryStatus, string> = {
  proposed: '已提出',
  accepted: '已接受',
  rejected: '已拒绝',
  sealed_validated: '封闭验证通过',
  sealed_failed: '封闭验证失败',
};

function statusTone(s: DiscoveryStatus): 'good' | 'bad' | 'warn' | 'accent' | 'neutral' {
  switch (s) {
    case 'sealed_validated': return 'good';
    case 'accepted': return 'accent';
    case 'sealed_failed': return 'warn';
    case 'rejected': return 'bad';
    default: return 'neutral';
  }
}

// 窗口时间线条
const WindowTimeline: React.FC<{ windows: NonNullable<Discovery['windows']> }> = ({ windows }) => {
  const segs = [
    { key: 'train', label: '训练段 Train', range: windows.train, c: color.accent, note: 'LLM 提出因子' },
    { key: 'val', label: '验证段 Val', range: windows.val, c: color.warn, note: '机械门控判定' },
    { key: 'sealed', label: '封闭段 Sealed', range: windows.sealed, c: color.good, note: '仅开启一次' },
  ];
  return (
    <div style={{ display: 'flex', gap: 6 }}>
      {segs.map((s) => (
        <div
          key={s.key}
          style={{
            flex: 1,
            background: color.surface2,
            border: `1px solid ${color.border}`,
            borderTop: `3px solid ${s.c}`,
            borderRadius: 10,
            padding: '12px 14px',
          }}
        >
          <div style={{ fontSize: 12, fontWeight: 600, color: s.c }}>{s.label}</div>
          <div className="mono" style={{ fontSize: 12, color: color.text, marginTop: 6 }}>
            {s.range?.[0]} → {s.range?.[1]}
          </div>
          <div style={{ fontSize: 11, color: color.textFaint, marginTop: 6 }}>{s.note}</div>
        </div>
      ))}
    </div>
  );
};

// train→val→sealed 三点 IC sparkline
const Sparkline: React.FC<{ pts: (number | null)[] }> = ({ pts }) => {
  const valid = pts.map((p) => (p == null ? null : p));
  const labels = ['训练', '验证', '封闭'];
  const option = {
    backgroundColor: 'transparent',
    grid: { top: 8, bottom: 18, left: 6, right: 6, containLabel: true },
    tooltip: {
      trigger: 'axis' as const,
      ...tooltipStyle,
      formatter: (ps: { dataIndex: number; value: number | null }[]) =>
        ps.map((p) => `${labels[p.dataIndex]} IC：${p.value == null ? '—' : fmt(p.value)}`).join('<br/>'),
    },
    xAxis: {
      type: 'category' as const,
      data: labels,
      axisLabel: { color: color.textFaint, fontSize: 10 },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
    },
    yAxis: { type: 'value' as const, show: false, scale: true },
    series: [
      {
        type: 'line' as const,
        data: valid,
        connectNulls: false,
        symbolSize: 7,
        lineStyle: { width: 2, color: color.accent },
        itemStyle: {
          color: (p: { value: number | null }) =>
            p.value == null ? color.textFaint : p.value >= 0 ? color.good : color.bad,
        },
        markLine: {
          silent: true,
          symbol: 'none',
          lineStyle: { color: color.borderStrong, type: 'dashed' as const, width: 1 },
          data: [{ yAxis: 0 }],
          label: { show: false },
        },
      },
    ],
  };
  return <ReactECharts option={option} style={{ height: 90 }} />;
};

const TrialCard: React.FC<{ t: DiscoveryTrial }> = ({ t }) => {
  const accepted = t.status === 'accepted';
  const rejected = t.status === 'rejected';
  const edge = accepted ? color.good : rejected ? color.bad : color.borderStrong;
  return (
    <div
      className="card hoverable"
      style={{ borderLeft: `3px solid ${edge}`, padding: '14px 16px' }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 8 }}>
        <span className="mono" style={{ fontSize: 13, color: color.accent, fontWeight: 600 }}>{t.candidate_id}</span>
        <Badge tone={statusTone(t.status)}>{accepted ? '✓ 接受' : '✕ 拒绝'}</Badge>
      </div>
      <code
        style={{
          display: 'block',
          fontFamily: font.mono,
          fontSize: 11.5,
          color: color.text,
          background: color.bg,
          border: `1px solid ${color.border}`,
          borderRadius: 6,
          padding: '7px 10px',
          marginBottom: 10,
          overflowX: 'auto',
        }}
      >
        {t.formula}
      </code>
      <div style={{ fontSize: 12, color: color.text, marginBottom: 4 }}>
        <span style={{ color: color.textFaint }}>假设：</span>{t.hypothesis}
      </div>
      <div style={{ fontSize: 11.5, color: color.textMuted, marginBottom: 10, lineHeight: 1.6 }}>
        <span style={{ color: color.textFaint }}>机制：</span>{t.mechanism}
      </div>
      <div style={{ display: 'flex', gap: 16, fontSize: 12, marginBottom: 10 }}>
        <span>预期方向：<span className="mono" style={{ color: t.expected_sign >= 0 ? color.good : color.bad }}>{t.expected_sign >= 0 ? '+' : '−'}</span></span>
        <span>训练 IC：<Num v={t.train_ic} /></span>
        <span>验证 IC：<Num v={t.val_ic} /></span>
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5, marginBottom: t.gate.reason ? 8 : 0 }}>
        <GateChip label="不变性" ok={t.gate.invariant_pass} />
        <GateChip label="非重复" ok={t.gate.not_duplicate} />
        <GateChip label="验证显著" ok={t.gate.val_significant} />
        <GateChip label="方向一致" ok={t.gate.sign_matches} />
        <GateChip label="训练验证一致" ok={t.gate.train_val_consistent} />
      </div>
      {t.gate.reason && (
        <div style={{ fontSize: 11, color: color.warn, background: color.warnSoft, borderRadius: 6, padding: '5px 9px' }}>
          门控结论：{t.gate.reason}
        </div>
      )}
    </div>
  );
};

const AlphaCardRow: React.FC<{ c: AlphaCard }> = ({ c }) => {
  const validated = c.status === 'sealed_validated';
  return (
    <div
      className="card hoverable"
      style={{ borderLeft: `3px solid ${validated ? color.good : color.warn}`, padding: '14px 16px' }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
        <span className="mono" style={{ fontSize: 13, color: color.text, fontWeight: 600 }}>{c.card_id}</span>
        <Badge tone={statusTone(c.status)}>
          {validated ? '✓ 封闭验证通过' : '○ 封闭验证失败'}
        </Badge>
      </div>
      <code
        style={{
          display: 'block', fontFamily: font.mono, fontSize: 11, color: color.textMuted,
          background: color.bg, border: `1px solid ${color.border}`, borderRadius: 6,
          padding: '6px 9px', marginBottom: 8, overflowX: 'auto',
        }}
      >
        {c.formula}
      </code>
      <div style={{ display: 'flex', gap: 14, fontSize: 11.5, marginBottom: 8 }}>
        <span>训练 <Num v={c.train_ic} /></span>
        <span>→ 验证 <Num v={c.val_ic} /></span>
        <span>→ 封闭 <Num v={c.sealed_ic} /></span>
      </div>
      <Sparkline pts={[c.train_ic, c.val_ic, c.sealed_ic]} />
    </div>
  );
};

// ---- 多因子组合（ensemble）----
const EnsembleSection: React.FC<{ ensemble: Ensemble | null | undefined; bestSingleAbs: number | null | undefined; bestCardId?: string }> = ({
  ensemble,
  bestSingleAbs,
  bestCardId,
}) => {
  // null：未找到有增量组合 —— 优雅降级
  if (!ensemble) {
    return (
      <Card title="多因子组合" hint="贪心前向选择" style={{ marginBottom: 24 }} pad>
        <div
          style={{
            display: 'flex', alignItems: 'center', gap: 12,
            background: color.surface2, borderRadius: 12, padding: '16px 18px',
          }}
        >
          <span style={{ fontSize: 22 }}>􀂓</span>
          <div>
            <div style={{ fontSize: 14, color: color.text, fontWeight: 500 }}>
              组合器未找到超过单因子的有增量组合
            </div>
            <div style={{ fontSize: 12.5, color: color.textMuted, marginTop: 3 }}>
              所有候选与已选因子高度相关或边际增量为负，保留最佳单因子
              {bestCardId ? <>（<span className="mono" style={{ color: color.accent }}>{bestCardId}</span>）</> : null}
              {bestSingleAbs != null ? <>，其封闭段 |IC| = <span className="mono" style={{ color: color.text }}>{fmt(bestSingleAbs)}</span></> : null}
              。
            </div>
          </div>
        </div>
      </Card>
    );
  }

  const traj = ensemble.selection_trajectory ?? [];
  const constituents = ensemble.constituents ?? [];
  const validated = ensemble.status === 'ensemble_sealed_validated';
  const beats = ensemble.beats_best_single === true;
  const bestAbs = ensemble.best_single_sealed_abs_ic ?? bestSingleAbs ?? null;
  const comboAbs = ensemble.sealed_ic != null ? Math.abs(ensemble.sealed_ic) : null;

  // 组合增益曲线：每加入一个因子 val_ic 的变化
  const trajOption = {
    backgroundColor: 'transparent',
    grid: { top: 28, bottom: 60, left: 56, right: 24, containLabel: true },
    tooltip: {
      trigger: 'axis' as const,
      ...tooltipStyle,
      formatter: (ps: { dataIndex: number; value: number | null }[]) => {
        const i = ps[0]?.dataIndex ?? 0;
        const p = traj[i];
        return `第 ${p?.n_factors} 个因子<br/>加入：<b>${p?.added_card ?? ''}</b><br/>验证 IC：${fmt(p?.val_ic)}`;
      },
    },
    xAxis: {
      type: 'category' as const,
      data: traj.map((t) => t.added_card),
      axisLabel: { color: color.textMuted, fontSize: 11, rotate: 24, fontFamily: font.mono },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
    },
    yAxis: valueAxis('验证段 IC'),
    series: [
      {
        type: 'line' as const,
        data: traj.map((t) => t.val_ic),
        smooth: true,
        symbolSize: 9,
        lineStyle: { width: 3, color: color.accent },
        itemStyle: { color: color.accent, borderColor: color.surface, borderWidth: 2 },
        areaStyle: {
          color: {
            type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [
              { offset: 0, color: color.accentSoft },
              { offset: 1, color: 'rgba(0,0,0,0)' },
            ],
          },
        },
        label: { show: true, position: 'top' as const, color: color.textMuted, fontSize: 10, formatter: (p: { value: number | null }) => fmt(p.value, 3) },
      },
    ],
  };

  return (
    <Card
      title="多因子组合"
      hint="贪心前向选择 · 组合增益"
      right={<Badge tone={validated ? 'good' : 'warn'}>{validated ? '✓ 组合封闭验证通过' : '○ 组合封闭验证失败'}</Badge>}
      style={{ marginBottom: 24 }}
      pad
    >
      <div style={{ fontSize: 13, color: color.textMuted, lineHeight: 1.6, marginBottom: 16 }}>
        在已通过验证的单因子上贪心前向选择，每步纳入对验证段 IC <Term tip="把候选因子加入当前组合后，组合验证 IC 的提升幅度；只选边际增量为正且与已选因子低相关者">边际增量</Term>最大且与已选低相关的因子；组合在密封段只评估一次。
      </div>

      {/* 组合增益曲线（核心可视化） */}
      <div className="group-header">组合增益：每纳入一个因子的验证 IC 变化</div>
      {traj.length > 0 ? (
        <ReactECharts option={trajOption} style={{ height: 240 }} />
      ) : (
        <Empty msg="无选择轨迹" />
      )}

      {/* 组合 IC 进展 + 组合 vs 最佳单因子 */}
      <div className="grid grid-2" style={{ marginTop: 16 }}>
        <div style={{ background: color.surface2, borderRadius: 12, padding: '14px 16px' }}>
          <div style={{ fontSize: 13, color: color.textMuted, marginBottom: 10 }}>组合 IC 进展（训练 → 验证 → 封闭）</div>
          <div style={{ display: 'flex', gap: 14, fontSize: 14, alignItems: 'baseline' }}>
            <span>训练 <Num v={ensemble.train_ic} /></span>
            <span style={{ color: color.textFaint }}>→</span>
            <span>验证 <Num v={ensemble.val_ic} /></span>
            <span style={{ color: color.textFaint }}>→</span>
            <span>封闭 <Num v={ensemble.sealed_ic} /></span>
          </div>
          <Sparkline pts={[ensemble.train_ic ?? null, ensemble.val_ic ?? null, ensemble.sealed_ic ?? null]} />
        </div>

        <div style={{ background: color.surface2, borderRadius: 12, padding: '14px 16px' }}>
          <div style={{ fontSize: 13, color: color.textMuted, marginBottom: 10 }}>组合 vs 最佳单因子（封闭段 |IC|）</div>
          <div className="grid grid-2" style={{ gap: 10 }}>
            <MiniStat label="最佳单因子 |IC|" value={fmt(bestAbs)} />
            <MiniStat label="组合 |IC|" value={fmt(comboAbs)} tone={beats ? 'good' : 'default'} />
          </div>
          <div style={{ marginTop: 12 }}>
            <Badge tone={beats ? 'good' : 'warn'}>
              {beats ? '✓ 组合优于最佳单因子' : '○ 组合未超过最佳单因子'}
            </Badge>
          </div>
        </div>
      </div>

      {/* 成分因子列表 */}
      <div className="group-header" style={{ marginTop: 18 }}>成分因子（{constituents.length}）· 边际贡献</div>
      <ConstituentList constituents={constituents} />

      {/* 成分互补性说明 */}
      <div
        style={{
          marginTop: 12, background: color.accentSoft, borderRadius: 12, padding: '11px 14px',
          fontSize: 12.5, color: color.text, lineHeight: 1.6,
        }}
      >
        <span style={{ color: color.accent, fontWeight: 600 }}>为何互补：</span>
        贪心前向选择每步只纳入与已选因子<Term tip="新因子与已选因子的相关性低，才能在不重复已有信息的前提下提升组合 IC">低相关</Term>且边际增量为正的因子，因此各成分对验证 IC 的贡献彼此独立、可叠加。
        {traj.length >= 2 && traj[0]?.val_ic != null && traj[traj.length - 1]?.val_ic != null ? (
          <>
            {' '}组合验证 IC 由首因子的 <span className="mono">{fmt(traj[0].val_ic)}</span> 累积升至 <span className="mono">{fmt(traj[traj.length - 1].val_ic)}</span>，
            净增 <span className="mono" style={{ color: color.good }}>+{fmt((traj[traj.length - 1].val_ic ?? 0) - (traj[0].val_ic ?? 0))}</span>，即为成分互补带来的组合增益。
          </>
        ) : null}
      </div>
    </Card>
  );
};

// ---- 发现门控漏斗 ----
const GATE_STAGES = [
  { key: 'proposed', label: 'LLM 提出', tip: '所有候选试验' },
  { key: 'invariant', label: '通过不变性', tip: 'gate.invariant_pass' },
  { key: 'not_dup', label: '非重复', tip: '与已有因子不重复' },
  { key: 'val_sig', label: '验证显著', tip: '验证段 IC 显著' },
  { key: 'accepted', label: '门控接受', tip: '进入封闭评估' },
  { key: 'sealed_ok', label: '封闭验证通过', tip: '封闭段同号且显著' },
] as const;

function gateFunnelCounts(trials: DiscoveryTrial[], cards: AlphaCard[]) {
  const proposed = trials.length;
  const inv = trials.filter((t) => t.gate?.invariant_pass).length;
  const notDup = trials.filter((t) => t.gate?.invariant_pass && t.gate?.not_duplicate).length;
  const valSig = trials.filter((t) => t.gate?.invariant_pass && t.gate?.not_duplicate && t.gate?.val_significant).length;
  const accepted = trials.filter((t) => t.status === 'accepted' || t.status === 'sealed_validated' || t.status === 'sealed_failed').length;
  const sealedOk = cards.filter((c) => c.status === 'sealed_validated').length;
  return [proposed, inv, notDup, valSig, accepted, sealedOk];
}

const GateFunnel: React.FC<{ trials: DiscoveryTrial[]; cards: AlphaCard[] }> = ({ trials, cards }) => {
  if (trials.length === 0) return <Empty msg="无候选试验" />;
  const counts = gateFunnelCounts(trials, cards);
  const maxN = Math.max(1, counts[0]);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {GATE_STAGES.map((st, i) => {
        const n = counts[i];
        const frac = n / maxN;
        const prev = i === 0 ? n : counts[i - 1];
        const dropped = prev - n;
        return (
          <div key={st.key} style={{ display: 'grid', gridTemplateColumns: '120px minmax(0,1fr) 96px', gap: 12, alignItems: 'center' }}>
            <span style={{ fontSize: 12.5, color: color.textMuted }} title={st.tip}>{st.label}</span>
            <div style={{ height: 22, background: color.surface2, borderRadius: 6, overflow: 'hidden', position: 'relative' }}>
              <div
                style={{
                  width: `${Math.max(frac * 100, n > 0 ? 4 : 0)}%`, height: '100%',
                  background: i === GATE_STAGES.length - 1 ? color.good : color.accent,
                  opacity: 0.35 + 0.65 * frac, borderRadius: 6,
                  transition: 'width 0.4s ease',
                }}
              />
            </div>
            <span className="mono" style={{ fontSize: 12.5, color: color.text, textAlign: 'right' }}>
              {n}
              {i > 0 && dropped > 0 ? <span style={{ color: color.bad, fontSize: 11 }}> (−{dropped})</span> : null}
            </span>
          </div>
        );
      })}
    </div>
  );
};

const ConstituentList: React.FC<{ constituents: Ensemble['constituents'] }> = ({ constituents }) => {
  const list = constituents ?? [];
  if (list.length === 0) return <Empty msg="无成分因子" />;
  const maxAbs = Math.max(1e-9, ...list.map((c) => Math.abs(c.marginal_val_ic ?? 0)));
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {list.map((c) => {
        const v = c.marginal_val_ic ?? 0;
        const frac = Math.min(1, Math.abs(v) / maxAbs);
        return (
          <div
            key={c.card_id}
            style={{
              display: 'grid', gridTemplateColumns: 'minmax(0,1fr) 200px', gap: 14, alignItems: 'center',
              background: color.surface2, borderRadius: 12, padding: '11px 14px',
            }}
          >
            <div style={{ minWidth: 0 }}>
              <span className="mono" style={{ fontSize: 13, color: color.accent, fontWeight: 600 }}>{c.card_id}</span>
              <code
                style={{
                  display: 'block', fontFamily: font.mono, fontSize: 11, color: color.textMuted,
                  marginTop: 4, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                }}
                title={c.formula}
              >
                {c.formula}
              </code>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <div style={{ flex: 1, height: 8, background: color.bg, borderRadius: 4, overflow: 'hidden' }}>
                <div style={{ width: `${frac * 100}%`, height: '100%', background: v >= 0 ? color.good : color.bad, borderRadius: 4 }} />
              </div>
              <span className="mono" style={{ width: 66, textAlign: 'right', fontSize: 12, color: v >= 0 ? color.good : color.bad }}>
                {v >= 0 ? '+' : ''}{fmt(v)}
              </span>
            </div>
          </div>
        );
      })}
    </div>
  );
};

const DiscoveryView: React.FC<Props> = ({ runId }) => {
  const [data, setData] = useState<Discovery | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getDiscovery(runId).then((d) => { setData(d); setLoading(false); });
  }, [runId]);

  if (loading) return <div className="view"><LoadingSpinner /></div>;
  if (!data) return (
    <div className="view">
      <ViewHeader title="因子发现 Discovery" />
      <Empty msg="该运行无 discovery 产物（请选择含 LLM 因子发现的运行，如 run_full 或 discover_llm）" />
    </div>
  );
  if (data.error) return <ArtifactError msg={data.error} />;

  const s = data.summary ?? {};
  const primary = s.primary_metric_sealed_validated ?? s.n_sealed_validated ?? 0;
  const trials = data.trials ?? [];
  const cards = data.alpha_cards ?? [];
  const acceptedCards = cards.filter((c) => c.status === 'sealed_validated' || c.status === 'sealed_failed' || c.status === 'accepted');
  const usedLLM = data.used_llm === true;
  // 封闭段 |IC| 最大的卡片，用于 ensemble 为 null 时的“最佳单因子”兜底展示
  const bestSealedCard = cards
    .filter((c) => c.sealed_ic != null)
    .sort((a, b) => Math.abs(b.sealed_ic ?? 0) - Math.abs(a.sealed_ic ?? 0))[0];

  return (
    <div className="view">
      <ViewHeader
        title="因子发现 Discovery"
        subtitle="LBG 式 LLM 因子发现 · 密封评估协议（防过拟合 / 防谄媚）"
      />

      <Callout
        tone="good"
        what={
          <>
            本模块复现 <strong>LLM 主导的因子发现回路</strong>：
            LLM 提出带经济学假设的候选因子 → 机械门控用<Term tip="训练段之外的独立时间段，用于检验因子在样本外是否仍然有效">验证段</Term>判定接受或拒绝 →
            <Term tip="完全独立的最后一段时间，只在评估阶段开启一次，LLM 全程无法接触，用于无偏估计真实样本外表现">封闭测试段</Term>仅开启一次评估真实表现，LLM 永不接触。
          </>
        }
        read={[
          <>窗口时间线展示 训练 / 验证 / 封闭 三段的日期边界，越往右越接近真实样本外。</>,
          <>试验卡片中的五个门控信号全绿才会被接受；任一变红会触发拒绝并给出原因。</>,
          <>Alpha 卡片的三点折线（训练→验证→封闭 IC）衰减越平缓越可靠；封闭段保持同号且显著才算 <Term tip="封闭测试段上 IC 方向与预期一致且达到显著阈值，是唯一可信的成功判据">封闭验证通过</Term>。</>,
        ]}
        caveat={data.caveat || '封闭测试段仅开启一次，LLM 永不接触；设计文档无实测值，以下为真实分钟数据复现结果'}
      />

      {/* Provider / LLM 指示 */}
      <div style={{ display: 'flex', gap: 8, marginBottom: 16, flexWrap: 'wrap', alignItems: 'center' }}>
        <Badge tone={usedLLM ? 'accent' : 'neutral'}>
          推理：{llmLabel(data.provider)}
        </Badge>
        <Badge tone={usedLLM ? 'good' : 'warn'}>
          {usedLLM ? '✓ 真实 LLM 生成' : '○ 离线占位生成（未调用 LLM）'}
        </Badge>
        {data.config?.eval_combo && (
          <Badge tone="neutral">
            评估时点 {data.config.eval_combo.buy_time} → {data.config.eval_combo.sell_time}
          </Badge>
        )}
        {data.config?.ic_threshold != null && (
          <Badge tone="neutral">IC 阈值 {data.config.ic_threshold}</Badge>
        )}
      </div>

      {/* 窗口时间线 */}
      {data.windows && (
        <div style={{ marginBottom: 20 }}>
          <WindowTimeline windows={data.windows} />
        </div>
      )}

      {/* M-5 物理隔离 + M-6 跨 run 资产库 */}
      {(data.physical_isolation || data.alpha_store) && (
        <div className="grid grid-2" style={{ marginBottom: 20 }}>
          {data.physical_isolation && (
            <Card pad title={<Term tip="holdout 在内存中就被物理切出，发现循环不可见；封闭段仅在 holdout 上评估一次。把『LLM 永不接触封闭段』从纪律变成结构约束。">holdout 物理隔离（M-5）</Term>}>
              <div style={{ fontSize: 12.5, color: color.text, lineHeight: 1.7 }}>
                research <span className="mono" style={{ color: color.accent }}>{data.physical_isolation.research_range[0]} → {data.physical_isolation.research_range[1]}</span>
                <br />
                holdout <span className="mono" style={{ color: color.good }}>{data.physical_isolation.holdout_range[0]} → {data.physical_isolation.holdout_range[1]}</span>
              </div>
              <div style={{ fontSize: 11, color: color.textFaint, marginTop: 8, lineHeight: 1.5 }}>{data.physical_isolation.note}</div>
            </Card>
          )}
          {data.alpha_store && (
            <Card pad title={<Term tip="同一 DSL 因子跨 run 合并为一条资产并追加血缘；人工标注与机械门控物理隔离，人工结论永远不能翻转门控判定。">跨 run alpha 资产库（M-6）</Term>}>
              <div className="grid grid-3" style={{ gap: 8 }}>
                <MiniStat label="资产总数" value={data.alpha_store.n_assets} tone="accent" />
                <MiniStat label="封闭验证" value={data.alpha_store.n_sealed_validated} tone="good" />
                <MiniStat label="多 run 复现" value={data.alpha_store.n_multi_run} />
              </div>
              <div style={{ fontSize: 11, color: color.textFaint, marginTop: 8, lineHeight: 1.5 }}>
                人工标注 {data.alpha_store.n_annotated} 条（与机械门控隔离）· CLI <span className="mono">mfa alpha-store</span> 查看/标注
              </div>
            </Card>
          )}
        </div>
      )}

      {/* B-2 对抗 critic：最强封闭卡片 */}
      {data.critique?.best_card && (
        <div style={{ marginBottom: 20 }}>
          <CritiqueCard critique={data.critique.best_card} title={`对抗 critic · ${data.critique.best_card.card_id ?? '最强封闭卡片'}`} />
        </div>
      )}

      {/* 主指标统计 */}
      <div className="grid grid-4" style={{ marginBottom: 24 }}>
        <Stat
          label="封闭验证因子数"
          value={primary}
          tone={primary > 0 ? 'good' : 'warn'}
          sub="primary_metric_sealed_validated"
        />
        <Stat label="候选试验数" value={s.n_trials ?? trials.length} mono sub="LLM 提出的候选总数" />
        <Stat label="门控接受数" value={s.n_accepted ?? 0} mono tone="accent" sub="通过验证段门控" />
        <Stat
          label="封闭失败数"
          value={s.by_status?.sealed_failed ?? 0}
          mono
          tone="warn"
          sub="接受但封闭段未复现"
        />
      </div>

      {/* 多因子组合（headline） */}
      <EnsembleSection
        ensemble={data.ensemble}
        bestSingleAbs={s.best_single_sealed_abs_ic}
        bestCardId={bestSealedCard?.card_id}
      />

      {/* 发现门控漏斗 */}
      <Card title="发现门控漏斗" hint="候选逐级筛选存活数" style={{ marginBottom: 24 }} pad>
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 12 }}>
          读图：从“LLM 提出”到“封闭验证通过”逐级展示存活候选数，每级右侧括号内为被该关卡淘汰的数量；条越短说明该关卡越严格。
        </div>
        <GateFunnel trials={trials} cards={cards} />
      </Card>

      {/* 试验卡片 */}
      <Card title="候选试验" hint={`${trials.length} 个 · 绿框接受 / 红框拒绝`} style={{ marginBottom: 24 }} pad>
        {trials.length === 0 ? (
          <Empty />
        ) : (
          <div className="grid grid-2">
            {trials.map((t) => (
              <TrialCard key={t.candidate_id} t={t} />
            ))}
          </div>
        )}
      </Card>

      {/* Alpha 卡片 */}
      <Card
        title="Alpha 卡片（封闭评估）"
        hint="训练 → 验证 → 封闭 IC 进展"
        style={{ marginBottom: 24 }}
        pad
      >
        {acceptedCards.length === 0 ? (
          <Empty msg="无进入封闭评估的卡片" />
        ) : (
          <div className="grid grid-2">
            {acceptedCards.map((c) => (
              <AlphaCardRow key={c.card_id} c={c} />
            ))}
          </div>
        )}
      </Card>

      {/* 种子因子 + 记忆 */}
      <div className="grid grid-2">
        {(data.seeds_top?.length ?? 0) > 0 && (
          <Card title="种子因子（训练段 IC 排名）" pad>
            <table className="tbl">
              <thead>
                <tr><th>因子</th><th style={{ textAlign: 'right' }}>训练 IC</th></tr>
              </thead>
              <tbody>
                {(data.seeds_top ?? []).map((sd) => (
                  <tr key={sd.factor_id}>
                    <td className="mono" style={{ color: color.accent }}>{sd.factor_id}</td>
                    <td style={{ textAlign: 'right' }}><Num v={sd.train_ic} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        )}
        {(data.memory?.notes?.length ?? 0) > 0 && (
          <Card title="发现回路记忆（决策日志）" pad>
            <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12, color: color.textMuted, lineHeight: 1.9 }}>
              {(data.memory?.notes ?? []).map((n, i) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
          </Card>
        )}
      </div>
    </div>
  );
};

export default DiscoveryView;
