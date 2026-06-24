// 数据新鲜度实时动画（过程列）：覆盖环随增量补抓填充 + 逐日落地 ticker。
// 数据全部来自 phase=数据新鲜度 的事件流（snapshot 覆盖快照 / 逐日「采集 YYYY-MM-DD」 / result 结论）。
import React from 'react';
import type { AgentEvent } from '../types';
import { color, font } from '../theme';

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

const DataFreshnessLive: React.FC<{ events: AgentEvent[]; live: boolean }> = ({ events, live }) => {
  const fresh = events.filter((e) => e.phase === '数据新鲜度');
  if (fresh.length === 0) return null;

  const snap = fresh.find((e) => e.title === 'overlap 检查');
  const days = fresh.filter((e) => e.kind === 'info' && (e.title || '').startsWith('采集 '));
  const result = fresh.find((e) => e.kind === 'result');

  const need = num(snap?.metrics?.['需要']) ?? 0;
  const haveBefore = num(snap?.metrics?.['覆盖']) ?? 0;
  const missing = num(snap?.metrics?.['缺口']) ?? 0;
  const fetched = days.length;
  const haveNow = Math.min(need || haveBefore + fetched, haveBefore + fetched);
  const itemsSum = days.reduce((s, e) => s + (num(e.metrics?.['新增']) ?? 0), 0);

  // 环几何
  const SIZE = 188, STROKE = 13, R = (SIZE - STROKE) / 2, C = 2 * Math.PI * R, CX = SIZE / 2;
  const denom = need > 0 ? need : Math.max(1, haveNow);
  const coveredFrac = Math.max(0, Math.min(1, haveBefore / denom));
  const fetchedFrac = Math.max(0, Math.min(1, haveNow / denom));
  const coveredLen = coveredFrac * C;
  const fetchedIncLen = Math.max(0, (fetchedFrac - coveredFrac) * C);

  // 补抓中：有逐日事件即视为进行中（直播与回放通用，状态与正在增长的环/ticker 一致）
  const fetching = !result && fetched > 0;
  const showDot = live && !result;
  const statusText = result
    ? (result.title || '完成')
    : fetching
      ? `增量补抓中… 已补 ${fetched} 天${itemsSum ? ` · ${itemsSum.toLocaleString()} 条` : ''}`
      : snap
        ? (missing > 0 ? `发现缺口 ${missing} 天，准备增量补抓…` : '窗口已完整覆盖')
        : '比对覆盖中…';
  const statusColor = result
    ? (result.level === 'bad' ? color.bad : result.level === 'warn' ? color.warn : color.good)
    : fetching ? color.accent : color.textMuted;

  const recent = days.slice(-6).reverse();

  return (
    <div className="card card-pad" style={{ marginBottom: 12 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', marginBottom: 10 }}>
        <span style={{ fontSize: 13.5, fontWeight: 600, letterSpacing: '-0.01em' }}>舆情新鲜度 · Overlap</span>
        <span style={{ fontSize: 11, color: color.textFaint, fontFamily: font.mono }}>
          {result ? '已完成' : fetching ? '增量中' : '检查中'}
        </span>
      </div>

      <div style={{ display: 'flex', gap: 18, alignItems: 'center', flexWrap: 'wrap' }}>
        {/* 覆盖环 */}
        <div style={{ position: 'relative', width: SIZE, height: SIZE, flexShrink: 0 }}>
          <svg width={SIZE} height={SIZE} style={{ transform: 'rotate(-90deg)' }}>
            <circle cx={CX} cy={CX} r={R} fill="none" stroke={color.surface2} strokeWidth={STROKE} />
            {/* 已有覆盖（绿） */}
            <circle cx={CX} cy={CX} r={R} fill="none" stroke={color.good} strokeWidth={STROKE} strokeLinecap="round"
                    strokeDasharray={`${coveredLen} ${C}`} style={{ transition: 'stroke-dasharray .6s ease' }} />
            {/* 增量补抓（accent，随逐日事件增长） */}
            {fetchedIncLen > 0.5 && (
              <circle cx={CX} cy={CX} r={R} fill="none" stroke={color.accent} strokeWidth={STROKE} strokeLinecap="round"
                      strokeDasharray={`${fetchedIncLen} ${C}`} strokeDashoffset={`${-coveredLen}`}
                      style={{ transition: 'stroke-dasharray .6s ease' }} />
            )}
          </svg>
          <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center' }}>
            <div className="mono" style={{ fontSize: 30, fontWeight: 700, letterSpacing: '-0.02em', lineHeight: 1 }}>
              {need > 0 ? haveNow : '—'}
            </div>
            <div style={{ fontSize: 11.5, color: color.textMuted, marginTop: 3 }}>/ {need || '—'} 日覆盖</div>
            {fetched > 0 && <div style={{ fontSize: 11, color: color.accent, marginTop: 4, fontWeight: 600 }}>+{fetched} 增量</div>}
            {showDot && <span className="live-dot" style={{ marginTop: 6 }} />}
          </div>
        </div>

        {/* 状态 + 逐日 ticker */}
        <div style={{ flex: 1, minWidth: 180 }}>
          <div style={{ fontSize: 13, color: statusColor, fontWeight: 600, lineHeight: 1.5, marginBottom: 10 }}>{statusText}</div>
          {recent.length > 0 ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              {recent.map((e, i) => (
                <div key={e.seq} style={{ display: 'flex', alignItems: 'center', gap: 8, animation: 'fade-in .4s ease both' }}>
                  <span style={{ color: color.good, fontSize: 12 }}>✓</span>
                  <span style={{ fontSize: 12, fontFamily: font.mono, color: i === 0 ? color.text : color.textMuted }}>
                    {(e.title || '').replace('采集 ', '')}
                  </span>
                  <span style={{ fontSize: 11, color: color.textFaint, marginLeft: 'auto' }}>
                    {num(e.metrics?.['新增']) ?? 0} 条
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <div style={{ fontSize: 12, color: color.textFaint, lineHeight: 1.6 }}>
              运行前比对本次窗口与本地舆情覆盖；若有缺口，按需实时增量补抓（补窗口缺口 + 最近尾部）。
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default React.memo(DataFreshnessLive);
