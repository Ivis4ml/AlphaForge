// MCTS 过程动画（过程列）：单搜索器 PUCT 树搜索的简洁可视化，与 GRPO 星座同一视觉语言但表达"单搜索器
// 沿最优前缀逐层加因子深入"。搜索器在顶，最优链向下生长成脊柱；探针持续下探（PUCT 选择）；每层旁挂分支桩
// 表示被探索但未选中的替代；外圈轮次进度与 GRPO 一致。数据：优先用 factor_combo（最优链/轮次/净Sharpe），
// 直播未出产物时从事件诚实推断（"组合 …" 标题取当前最优链、"MCTS 树搜索 · 第 X 轮" 计轮次），不造数。
import React, { useMemo } from 'react';
import type { AgentEvent, FactorCombo } from '../types';
import { color, font } from '../theme';

function sharpeColor(s: number | null | undefined): string {
  if (s == null) return color.accent;
  if (s >= 1) return color.good;
  if (s >= 0) return color.accent;
  return color.bad;
}

const MctsSearchLive: React.FC<{ events: AgentEvent[]; live: boolean; revealed?: boolean; combo?: FactorCombo | null; progress?: number }>
  = ({ events, live, revealed, combo, progress = 0 }) => {
  // 直播态由 live 决定；回放态须等揭示到末尾(revealed)，否则结构态(描金叶/已完成)会在回放首帧就终态化。
  const done = live ? false : (revealed ?? true);
  const front0 = combo?.pareto_front?.[0];

  // 最优链：有产物用 pareto_front[0]（与 MctsTree 同口径按字典序），否则从直播事件取当前最优"组合 …"。
  const chain = useMemo<string[]>(() => {
    if (front0?.factors?.length) return [...front0.factors].sort();
    const cands = events.filter((e) => typeof e.title === 'string' && e.title.startsWith('组合 '));
    if (!cands.length) return [];
    let best: AgentEvent = cands[cands.length - 1]; let bestS = -Infinity;
    for (const e of cands) {
      const m = e.metrics as Record<string, unknown> | undefined;
      const s = m ? Number(m['净Sharpe']) : NaN;
      if (Number.isFinite(s) && s > bestS) { bestS = s; best = e; }
    }
    return (best.title ?? '').replace(/^组合\s*/, '').split('+').map((x) => x.trim()).filter(Boolean);
  }, [front0, events]);

  const bestSharpe = front0?.objectives?.net_sharpe ?? null;
  const roundsRun = combo?.rounds?.length
    ?? events.filter((e) => typeof e.title === 'string' && e.title.includes('MCTS 树搜索 · 第')).length;
  const maxRounds = combo?.config?.max_rounds ?? null;
  const ringFrac = done && maxRounds ? Math.min(1, roundsRun / Math.max(1, maxRounds)) : Math.max(0, Math.min(1, progress));

  // 展示上限：脊柱最多 6 层（组合最大因子数 ≤ 8），过长收尾省略，避免过高。
  const shown = chain.slice(0, 6);
  const overflow = chain.length - shown.length;
  const levels = shown.length;

  // SVG 几何（竖向树，适配窄过程列）
  const CX = 92, Y0 = 28, DY = 54;
  const leafY = Y0 + DY * Math.max(1, levels);
  const height = leafY + (overflow > 0 ? 34 : 18);
  const fall = leafY - Y0;
  const abbr = (f: string) => { const t = f.replace(/_/g, ' '); return t.length > 18 ? `${t.slice(0, 17)}…` : t; };

  return (
    <div className="card" style={{ padding: '12px 14px', marginBottom: 16 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
        <span className="working-dot" style={{ background: done ? color.good : color.accent, animation: done ? 'none' : undefined }} />
        <span style={{ fontWeight: 600, fontSize: 13 }}>MCTS 树搜索 · 单搜索器{done ? '（已完成）' : '…'}</span>
        <span className="mono" style={{ marginLeft: 'auto', fontSize: 11.5, color: color.textMuted }}>
          {maxRounds ? `第 ${roundsRun}/${maxRounds} 轮` : `${roundsRun} 轮`}
        </span>
      </div>

      {/* 顶部进度条（与 GRPO 外环轮次等价的进度观感） */}
      <div style={{ height: 3, borderRadius: 2, background: 'var(--separator)', marginBottom: 8, overflow: 'hidden' }}>
        <div style={{ height: '100%', width: `${Math.round(ringFrac * 100)}%`, background: done ? color.good : color.accent, transition: 'width .5s ease' }} />
      </div>

      {levels === 0 ? (
        <div style={{ fontSize: 12, color: color.textFaint, padding: '20px 4px', textAlign: 'center' }}>
          正在展开搜索树…（PUCT 沿最优前缀逐层深入）
        </div>
      ) : (
        <svg viewBox={`0 0 300 ${height}`} style={{ display: 'block', margin: '0 auto', width: '100%', maxWidth: 300 }} role="group"
             aria-label={`MCTS 最优链：搜索器 → ${shown.join(' → ')}${overflow > 0 ? ` …(+${overflow})` : ''}；进度 ${Math.round(ringFrac * 100)}%`}>
          {/* 主干边 */}
          {Array.from({ length: levels }).map((_, i) => (
            <line key={`e${i}`} x1={CX} y1={Y0 + DY * i} x2={CX} y2={Y0 + DY * (i + 1)} stroke="var(--separator-strong)" strokeWidth={2} />
          ))}
          {/* 分支桩：被探索但未选中的替代（示意 PUCT 的多分支）。不在最优叶下方画桩（叶之后无分支，避免与 ★=最优叶 矛盾）。 */}
          {Array.from({ length: Math.max(0, levels - 1) }).map((_, i) => {
            const y = Y0 + DY * (i + 1);
            return (
              <g key={`b${i}`} opacity={0.55}>
                <line x1={CX} y1={y} x2={CX - 28} y2={y + 15} stroke="var(--separator)" strokeWidth={1} />
                <circle cx={CX - 28} cy={y + 15} r={3} fill="none" stroke="var(--separator-strong)" strokeWidth={1} />
                <line x1={CX} y1={y} x2={CX + 28} y2={y + 15} stroke="var(--separator)" strokeWidth={1} />
                <circle cx={CX + 28} cy={y + 15} r={3} fill="none" stroke="var(--separator-strong)" strokeWidth={1} />
              </g>
            );
          })}
          {/* 探针：从搜索器沿最优链持续下探（PUCT 选择路径），轻量循环以保持"在搜索"的观感；
              仅描一个点、不重新生长整条脊柱（避免此前回放反复重播的突兀）；reduced-motion 下全局停用。 */}
          <g style={{ animation: `mcts-probe-fall ${done ? 2.6 : 1.9}s ease-in-out infinite`, ['--fall' as string]: `${fall}px` } as React.CSSProperties}>
            <circle cx={CX} cy={Y0} r={5} fill={done ? color.good : color.accent} />
          </g>
          {/* 搜索器 */}
          <g className="mcts-node">
            <circle cx={CX} cy={Y0} r={13} fill="var(--surface)" stroke={done ? color.good : color.accent} strokeWidth={1.8} />
            <text x={CX} y={Y0 + 3.3} textAnchor="middle" style={{ fontSize: 9, fill: color.textMuted }}>搜索器</text>
          </g>
          {/* 链节点 + 因子标签 */}
          {shown.map((f, i) => {
            const y = Y0 + DY * (i + 1);
            const leaf = i === levels - 1;
            return (
              <g key={`${f}-${i}`} className={`mcts-node ${leaf && done ? 'gold' : ''}`} style={{ ['--d' as string]: `${i * 170 + 140}ms` } as React.CSSProperties}>
                <circle cx={CX} cy={y} r={12} fill={leaf ? color.goodSoft : 'var(--surface-2)'}
                        stroke={leaf ? color.good : sharpeColor(leaf ? bestSharpe : null)} strokeWidth={leaf ? 2.4 : 1.6} />
                <text x={CX} y={y + 3.3} textAnchor="middle" style={{ fontSize: 9.5, fontWeight: 700, fill: leaf ? color.good : color.textMuted }}>{leaf ? '★' : i + 1}</text>
                <text x={CX + 22} y={y + 3.6} style={{ fontSize: 11, fill: color.text, fontFamily: font.mono }}>{abbr(f)}</text>
              </g>
            );
          })}
          {overflow > 0 && (
            <text x={CX} y={leafY + 24} textAnchor="middle" style={{ fontSize: 10, fill: color.textFaint }}>+{overflow} 更深层…</text>
          )}
        </svg>
      )}

      {levels > 0 && (
        <div style={{ fontSize: 11.5, color: color.textMuted, marginTop: 6, lineHeight: 1.6 }}>
          {done ? '当选最优链' : '当前最优链'} <b className="mono" style={{ color: color.good }}>{shown.join(' → ')}{overflow > 0 ? ' …' : ''}</b>
          {bestSharpe != null && <span>（净Sharpe {bestSharpe.toFixed(2)}）</span>}
        </div>
      )}
      <div style={{ fontSize: 10.5, color: color.textFaint, marginTop: 4, lineHeight: 1.6 }}>
        搜索器沿最优前缀逐层加因子深入（PUCT 探针下探）· 分支桩=被探索未选中的替代 · ★=最优叶 · 完整树/曲线见右侧「组合构建」MCTS 分页
      </div>
    </div>
  );
};

export default React.memo(MctsSearchLive);
