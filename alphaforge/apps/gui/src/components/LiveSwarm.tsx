// 中间过程列里的"GRPO 群体搜索"实时泳道：把带 worker 标记的事件按视角分车道，
// 候选随事件到达逐个点亮，最新活动的车道脉冲，给出"派出多 Agent 并行"的现场感。
import React from 'react';
import type { AgentEvent } from '../types';
import { color } from '../theme';

const LENS_NAME: Record<number, string> = {
  1: '短期反转', 2: '量价异动', 3: '波动与路径', 4: 'VWAP 与形态', 5: '跨类交互', 6: '动量延续',
};

const LiveSwarm: React.FC<{ events: AgentEvent[]; live: boolean }> = ({ events, live }) => {
  const workerEvents = events.filter((e) => e.worker != null);
  if (workerEvents.length === 0) return null;

  const lanes = new Map<number, { name: string; count: number; last: AgentEvent }>();
  workerEvents.forEach((e) => {
    const w = e.worker as number;
    const cur = lanes.get(w) || { name: LENS_NAME[w] || `工人 ${w}`, count: 0, last: e };
    if (e.kind === 'result' || e.kind === 'info') cur.count += 1;
    cur.last = e;
    lanes.set(w, cur);
  });
  const lastWorker = workerEvents[workerEvents.length - 1].worker;
  const done = !live;

  return (
    <div className="swarm-strip" style={{ marginBottom: 14 }}>
      <div className="swarm-strip-head">
        <span className="working-dot" style={{ background: done ? color.good : color.accent, animation: done ? 'none' : undefined }} />
        <span style={{ fontWeight: 600 }}>GRPO 群体搜索 · {lanes.size} 个 Agent 并行{done ? '（已完成）' : '…'}</span>
      </div>
      <div className="swarm-grid">
        {[...lanes.entries()].map(([w, l]) => {
          const m = l.last.metrics || {};
          return (
            <div key={w} className={`swarm-lane ${live && lastWorker === w ? 'cur' : ''}`}>
              <div className="swarm-lane-head">
                <span className="swarm-lane-title">{l.name}</span>
                <span style={{ fontSize: 11, color: color.textFaint }}>{l.count} 候选</span>
              </div>
              <div className="swarm-evt cur" style={{ marginTop: 4 }}>{l.last.title}</div>
              <div className="swarm-metrics">
                {Object.entries(m).slice(0, 3).map(([k, v]) => (
                  <span key={k} className="metric-chip" style={{ fontSize: 10.5 }}>
                    <span className="mk">{k}</span>
                    <span className="mv">{typeof v === 'number' ? (Math.abs(v) < 1 ? v.toFixed(3) : v.toFixed(2)) : String(v)}</span>
                  </span>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};

export default LiveSwarm;
