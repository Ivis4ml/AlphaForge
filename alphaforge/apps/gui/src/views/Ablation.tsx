import React, { useEffect, useMemo, useState } from 'react';
import { getAblation } from '../api';
import type { Ablation } from '../types';
import LoadingSpinner from '../components/LoadingSpinner';
import { Callout, Stat, Card, Badge, Term, Empty, ArtifactError, ViewHeader, Num } from '../components/ui';
import { color, fmt, fmtPct } from '../theme';

interface Props { runId: string }

type AblRow = Ablation['ablations'][number];

// 单行水平发散条（相对全行最大绝对值归一）
const DivBar: React.FC<{ value: number | null; max: number; pct?: boolean }> = ({ value, max, pct }) => {
  const v = value ?? 0;
  const frac = max > 0 ? Math.min(1, Math.abs(v) / max) : 0;
  const positive = v >= 0;
  const barColor = v === 0 ? color.textFaint : positive ? color.good : color.bad;
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
      {/* 负半轴 */}
      <div style={{ flex: 1, display: 'flex', justifyContent: 'flex-end', height: 16 }}>
        {!positive && (
          <div style={{ width: `${frac * 100}%`, background: barColor, borderRadius: '3px 0 0 3px', opacity: 0.85 }} />
        )}
      </div>
      <div style={{ width: 1, height: 16, background: color.borderStrong }} />
      {/* 正半轴 */}
      <div style={{ flex: 1, display: 'flex', height: 16 }}>
        {positive && v !== 0 && (
          <div style={{ width: `${frac * 100}%`, background: barColor, borderRadius: '0 3px 3px 0', opacity: 0.85 }} />
        )}
      </div>
      <span className="mono" style={{ width: 78, textAlign: 'right', fontSize: 12, color: barColor }}>
        {value == null ? '—' : (pct ? (v >= 0 ? '+' : '') + fmtPct(v) : (v >= 0 ? '+' : '') + fmt(v))}
      </span>
    </div>
  );
};

// 生成中文结论
function takeaway(a: AblRow): { text: string; tone: 'good' | 'bad' | 'neutral' } {
  const d = a.delta_rank_ic ?? 0;
  const name = a.desc || a.ablation;
  if (Math.abs(d) < 1e-4) {
    return { text: `${name}：对 IC 几乎无影响（Δ≈0），该环节贡献可忽略。`, tone: 'neutral' };
  }
  // delta = ablation - baseline；delta<0 表示关闭该环节后 IC 下降，说明该环节有正贡献
  if (d < 0) {
    return { text: `${name}：关闭后 IC 下降 ${fmt(Math.abs(d))}，说明该环节有正贡献，应保留。`, tone: 'good' };
  }
  return { text: `${name}：关闭后 IC 反而上升 ${fmt(d)}，说明该环节可能有害或冗余，可考虑移除。`, tone: 'bad' };
}

const AblationView: React.FC<Props> = ({ runId }) => {
  const [data, setData] = useState<Ablation | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getAblation(runId).then((d) => { setData(d); setLoading(false); });
  }, [runId]);

  const sorted = useMemo(() => {
    const arr = [...(data?.ablations ?? [])];
    arr.sort((a, b) => Math.abs(b.delta_rank_ic ?? 0) - Math.abs(a.delta_rank_ic ?? 0));
    return arr;
  }, [data]);

  const maxIc = useMemo(
    () => Math.max(1e-9, ...sorted.map((a) => Math.abs(a.delta_rank_ic ?? 0))),
    [sorted],
  );
  const maxRet = useMemo(
    () => Math.max(1e-9, ...sorted.map((a) => Math.abs(a.delta_return ?? 0))),
    [sorted],
  );

  if (loading) return <div className="view"><LoadingSpinner /></div>;
  if (!data) return (
    <div className="view"><ViewHeader title="消融对比 A/B Test" /><Empty /></div>
  );
  const anyData = data as unknown as Record<string, unknown>;
  if ('error' in anyData) return <ArtifactError msg={anyData.error as string} />;

  const base = data.baseline;

  return (
    <div className="view">
      <ViewHeader title="消融对比 A/B Test" subtitle={`目标因子 ${data.factor_id} · 逐一关闭处理环节，量化各环节贡献`} />

      <Callout
        what={
          <>
            消融实验把因子 <strong>{data.factor_id}</strong> 当作 A/B 对照：基线（baseline）保留全部处理，
            每行关闭一个环节，对比 <Term tip="排序信息系数：因子值排名与未来收益排名的相关性，衡量选股有效性，越大越好">RankIC</Term> 与
            <Term tip="按因子选出前 10% 标的的平均收益">top10% 收益</Term> 相对基线的变化（Δ）。
          </>
        }
        read={[
          <>每行的发散条向<strong style={{ color: color.bad }}>左红</strong>表示关闭后指标下降（该环节有贡献），向<strong style={{ color: color.good }}>右绿</strong>表示上升（该环节可能冗余）。</>,
          <>行已按影响绝对值从大到小排序，最上方即最关键的环节。</>,
          <>每行下方有一句中文结论，直接说明该环节是否应保留。</>,
        ]}
      />

      {/* 基线统计 */}
      <div className="grid grid-4" style={{ marginBottom: 20 }}>
        <Stat label="基线 RankIC" value={fmt(base?.rank_ic)} mono tone="accent" />
        <Stat label="基线 top10% 收益" value={fmtPct(base?.top10_mean_return)} mono />
        <Stat label="评估买入时点" value={data.eval_combo?.buy_time ?? '—'} mono />
        <Stat label="评估卖出时点" value={data.eval_combo?.sell_time ?? '—'} mono />
      </div>

      {/* A/B 对比表 */}
      <Card pad title="A/B 对比" hint="按 |ΔRankIC| 排序">
        {sorted.length === 0 ? (
          <Empty />
        ) : (
          <div>
            {/* 表头 */}
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: '1.6fr 1.4fr 1.4fr',
                gap: 16,
                padding: '0 4px 10px',
                fontSize: 11,
                color: color.textFaint,
                textTransform: 'uppercase',
                letterSpacing: '0.04em',
                borderBottom: `1px solid ${color.border}`,
              }}
            >
              <div>处理环节</div>
              <div>ΔRankIC（红=下降 绿=上升）</div>
              <div>Δ收益（top10%）</div>
            </div>

            {/* 基线行（置顶） */}
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: '1.6fr 1.4fr 1.4fr',
                gap: 16,
                alignItems: 'center',
                padding: '12px 4px',
                background: color.accentSoft,
                borderRadius: 8,
                marginTop: 8,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Badge tone="accent">基线 BASELINE</Badge>
                <span style={{ fontSize: 12, color: color.textMuted }}>保留全部处理</span>
              </div>
              <div className="mono" style={{ fontSize: 12, color: color.accent }}>{fmt(base?.rank_ic)}</div>
              <div className="mono" style={{ fontSize: 12, color: color.accent }}>{fmtPct(base?.top10_mean_return)}</div>
            </div>

            {/* 各消融行 */}
            {sorted.map((a, i) => {
              const t = takeaway(a);
              return (
                <div key={i} style={{ borderBottom: i < sorted.length - 1 ? `1px solid ${color.border}` : 'none' }}>
                  <div
                    style={{
                      display: 'grid',
                      gridTemplateColumns: '1.6fr 1.4fr 1.4fr',
                      gap: 16,
                      alignItems: 'center',
                      padding: '12px 4px 4px',
                    }}
                  >
                    <div>
                      <div className="mono" style={{ fontSize: 12.5, color: color.text }}>{a.ablation}</div>
                      <div style={{ fontSize: 11, color: color.textFaint, marginTop: 2 }}>{a.desc}</div>
                    </div>
                    <DivBar value={a.delta_rank_ic} max={maxIc} />
                    <DivBar value={a.delta_return} max={maxRet} pct />
                  </div>
                  <div
                    style={{
                      fontSize: 11.5,
                      color: t.tone === 'good' ? color.good : t.tone === 'bad' ? color.bad : color.textMuted,
                      padding: '2px 4px 12px',
                    }}
                  >
                    {t.text}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>

      {/* 绝对值明细表 */}
      <Card pad title="绝对值明细" style={{ marginTop: 20 }}>
        <table className="tbl">
          <thead>
            <tr>
              <th>消融项</th><th>说明</th>
              <th style={{ textAlign: 'right' }}>RankIC</th>
              <th style={{ textAlign: 'right' }}>top10% 收益</th>
              <th style={{ textAlign: 'right' }}>ΔRankIC</th>
              <th style={{ textAlign: 'right' }}>Δ收益</th>
            </tr>
          </thead>
          <tbody>
            {sorted.map((a, i) => (
              <tr key={i}>
                <td className="mono" style={{ color: color.accent }}>{a.ablation}</td>
                <td style={{ color: color.textMuted }}>{a.desc}</td>
                <td className="mono" style={{ textAlign: 'right' }}>{fmt(a.rank_ic)}</td>
                <td className="mono" style={{ textAlign: 'right' }}>{fmtPct(a.top10_mean_return)}</td>
                <td style={{ textAlign: 'right' }}><Num v={a.delta_rank_ic} signed /></td>
                <td style={{ textAlign: 'right' }}><Num v={a.delta_return} pct signed /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
};

export default AblationView;
