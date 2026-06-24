// GRPO 迭代动画：把"派出多 Agent → 多目标评分 → 反思总结 → 再派新 Agent 直到找到显著组合"
// 演成会自动播放的逐轮动画 + reward 曲线（每轮候选的净 Sharpe 分布 + 最优趋势 + 组内优势着色）。
// 默认折叠：只显示当前正在迭代的一轮（一个框持续动画，不再把每轮卡片纵向堆叠成长列）；
// 点击「展开全部」才铺开全部轮次供逐轮检视（用户：把可视卡片堆叠在一起，展开时再显示全部）。
import React, { useEffect, useMemo, useRef, useState } from 'react';
import type { ComboRound, ComboCandidate } from '../../types';
import { Card } from '../../components/ui';
import RewardCurve from '../../components/RewardCurve';
import { color, fmt } from '../../theme';

// 候选 reward 取净 Sharpe（回退净 OOS IC×100 量纲）；优势着色：高=绿、正=蓝、负/低=灰
function reward(c: { net_sharpe?: number | null; net_oos_ic?: number | null }): number | null {
  if (c.net_sharpe != null) return c.net_sharpe;
  if (c.net_oos_ic != null) return c.net_oos_ic * 100;
  return null;
}
function advTone(adv?: number): string {
  if (adv == null) return color.textFaint;
  if (adv >= 0.5) return color.good;
  if (adv > 0) return color.accent;
  return color.textFaint;
}

const GrpoFlow: React.FC<{ rounds: ComboRound[]; front: ComboCandidate[] }> = ({ rounds, front }) => {
  const frontIds = useMemo(() => new Set(front.map((c) => c.id)), [front]);
  const [revealed, setRevealed] = useState(0);   // 已揭示到第几轮（含）
  const [playing, setPlaying] = useState(true);
  const [expanded, setExpanded] = useState(false);
  const timer = useRef<number | null>(null);

  const n = rounds.length;
  const done = revealed >= n;
  useEffect(() => {
    if (!playing) return;
    if (revealed >= n) { setPlaying(false); return; }
    // 轮数多时加快揭示，使长迭代趋势能在合理时间内播完
    const iv = revealed === 0 ? 300 : Math.max(260, Math.min(900, Math.round(6000 / Math.max(1, n))));
    timer.current = window.setTimeout(() => setRevealed((r) => Math.min(n, r + 1)), iv);
    return () => { if (timer.current) window.clearTimeout(timer.current); };
  }, [revealed, playing, n]);

  const replay = () => { setRevealed(0); setPlaying(true); };

  // 当前轮（折叠态只显示这一轮）：播放中=正在揭示的那轮，播完=最后一轮。
  const curIdx = Math.max(0, Math.min(n - 1, revealed - 1));

  const renderRound = (r: ComboRound, on: boolean, cur: boolean, live = false) => (
    <div key={r.round} className={`grpo-round ${on ? 'on' : ''} ${cur ? 'cur' : ''} ${live ? 'live' : ''}`}>
      <div className="grpo-hub">
        <span className="grpo-rno">{live && <span className="grpo-live-dot" aria-hidden />}第 {r.round} 轮</span>
        <span className="grpo-note">{r.guidance?.notes || '反思中…'}</span>
      </div>
      <div className="grpo-agents">
        {(r.candidates ?? []).map((c, i) => {
          const sig = frontIds.has(c.id);
          return (
            <span
              key={c.id}
              className={`grpo-agent ${sig ? 'sig' : ''}`}
              style={{ '--d': `${i * 60}ms`, ...(sig ? {} : { borderColor: advTone(c.advantage), color: advTone(c.advantage) }) } as React.CSSProperties}
              title={`${c.factors.join(' + ')}\n净Sharpe ${fmt(reward(c), 2)} · 优势 ${fmt(c.advantage, 2)}${sig ? ' · ★显著前沿' : ''}`}
            >
              {sig && <span className="grpo-star">★</span>}
              {c.lens || c.factors[0]}
            </span>
          );
        })}
      </div>
    </div>
  );

  return (
    <Card pad style={{ marginBottom: 16 }}
      title="GRPO 迭代 · 派发 → 评分 → 反思 → 再派发"
      hint={`${revealed}/${n} 轮`}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 12, flexWrap: 'wrap' }}>
        <button className="btn-ghost" onClick={() => (done ? replay() : setPlaying((p) => !p))}>
          {done ? '⏮ 重播' : playing ? '⏸ 暂停' : '▶ 播放'}
        </button>
        <button className="btn-ghost" onClick={() => setExpanded((e) => !e)} aria-expanded={expanded}>
          {expanded ? '⊖ 收起' : `⊞ 展开全部 ${n} 轮`}
        </button>
        <span style={{ fontSize: 12, color: color.textFaint, minWidth: 0, flex: 1 }}>
          每轮派多视角 Agent 找组合,多目标打分后按组内相对优势反思,据规律再派下一轮,逼近显著组合(★=Pareto 前沿)。
        </span>
      </div>

      {/* 折叠：仅当前轮持续动画；展开：铺开全部轮次逐轮检视 */}
      <div className="grpo-flow">
        {expanded
          ? rounds.map((r, ri) => renderRound(r, ri < revealed, ri === revealed - 1))
          : (rounds[curIdx] ? renderRound(rounds[curIdx], true, !done, true) : null)}
      </div>
      {!expanded && (
        <div style={{ fontSize: 11, color: color.textFaint, marginTop: 6 }}>
          仅显示当前迭代轮（第 {rounds[curIdx]?.round ?? '—'} 轮）；点击「展开全部」查看逐轮明细。完整趋势见下方 reward 曲线。
        </div>
      )}

      <div style={{ marginTop: 14 }}>
        <div style={{ fontSize: 12, color: color.textMuted, marginBottom: 4 }}>迭代 reward 曲线</div>
        <RewardCurve rounds={rounds} revealed={revealed} />
      </div>
    </Card>
  );
};

export default GrpoFlow;
