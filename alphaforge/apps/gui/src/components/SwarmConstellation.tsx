// GRPO 群体编排拓扑（动态过程图，Round 9）：把"协调者 fan-out N 视角 agent → 各自提议/评估 → 反思中枢
// fan-in → 下一轮"的真实并行执行空间化为中心-辐射拓扑动画，取代静态泳道的线性观感。一切数据驱动：
// 节点=真实出现过的 worker；计数=result|info 累计；状态色=最新事件 level；粒子=事件驱动(think|tool 扇出/
// result|gate|info 扇入)一事件一颗飞完即销毁；外环=GRPO 轮次；done 描金=pareto_front[0] 所涉 lens。
// 无 worker 事件 → return null（react/discovery/旧 run 优雅退化）。纯 SVG+CSS+单 RAF，无新依赖。
import React, { useEffect, useImperativeHandle, useMemo, useRef, useState, forwardRef } from 'react';
import type { AgentEvent, FactorCombo } from '../types';
import { color } from '../theme';

const LENS_NAME: Record<number, string> = {
  1: '短期反转', 2: '量价异动', 3: '波动与路径', 4: 'VWAP 与形态', 5: '跨类交互', 6: '动量延续',
};
const LEVEL_COLOR: Record<string, string> = { good: color.good, warn: color.warn, bad: color.bad };
const CX = 180, CY = 180, R_NODE = 118, R_RING = 152;
const PARTICLE_MS = 720, PARTICLE_CAP = 60;

function prefersReduced(): boolean {
  return typeof window !== 'undefined' && window.matchMedia
    ? window.matchMedia('(prefers-reduced-motion: reduce)').matches : false;
}

interface Particle { id: number; fx: number; fy: number; tx: number; ty: number; color: string; t0: number; }
interface ParticleHandle { emit: (p: Omit<Particle, 'id' | 't0'>) => void; reset: () => void; }

// 粒子层：独立 RAF + 自有 state，只重渲染粒子（不触发节点/外环主结构每帧重渲染）。
const ParticleLayer = forwardRef<ParticleHandle, { reduceMotion: boolean; paused?: boolean }>(({ reduceMotion, paused }, ref) => {
  const list = useRef<Particle[]>([]);
  const raf = useRef<number | null>(null);
  const nextId = useRef(0);
  const pausedRef = useRef(false);
  const [, force] = useState(0);

  const hiddenRef = useRef(false);
  const offRef = useRef(false);
  const stop = () => { if (raf.current != null) { cancelAnimationFrame(raf.current); raf.current = null; } };
  const loop = () => {
    const now = performance.now();
    list.current = list.current.filter((p) => now - p.t0 < PARTICLE_MS);
    force((n) => n + 1);
    if (list.current.length && !pausedRef.current) raf.current = requestAnimationFrame(loop);
    else stop();
  };
  const start = () => { if (raf.current == null && !pausedRef.current && list.current.length) raf.current = requestAnimationFrame(loop); };
  const syncPause = () => { pausedRef.current = hiddenRef.current || offRef.current; if (pausedRef.current) stop(); else start(); };

  // 父级传入的可见性（IntersectionObserver）：滚出视口暂停 RAF，回到视口重启。
  useEffect(() => { offRef.current = !!paused; syncPause(); }, [paused]);

  useImperativeHandle(ref, () => ({
    emit: (p) => {
      if (reduceMotion) return;                              // reduced-motion：不发粒子、不启 RAF
      list.current.push({ ...p, id: nextId.current++, t0: performance.now() });
      if (list.current.length > PARTICLE_CAP) list.current.splice(0, list.current.length - PARTICLE_CAP);  // FIFO 上限
      start();
    },
    reset: () => { list.current = []; stop(); force((n) => n + 1); },
  }), [reduceMotion]);

  // 标签页隐藏时暂停 RAF；恢复时重启；卸载清理。
  useEffect(() => {
    hiddenRef.current = typeof document !== 'undefined' && document.hidden;   // 挂载即同步当前可见性（后台首挂不空跑 RAF）
    const onVis = () => { hiddenRef.current = document.hidden; syncPause(); };
    document.addEventListener('visibilitychange', onVis);
    return () => { document.removeEventListener('visibilitychange', onVis); stop(); };
  }, []);

  const now = performance.now();
  return (
    <g className="cons-particles">
      {list.current.map((p) => {
        const t = Math.min(1, (now - p.t0) / PARTICLE_MS);
        const e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;   // easeInOutQuad
        const x = p.fx + (p.tx - p.fx) * e, y = p.fy + (p.ty - p.fy) * e;
        return <circle key={p.id} cx={x} cy={y} r={3} fill={p.color} opacity={1 - t * 0.7} />;
      })}
    </g>
  );
});
ParticleLayer.displayName = 'ParticleLayer';

interface NodeInfo { w: number | string; name: string; count: number; last: AgentEvent; color: string; x: number; y: number; angle: number; }

const SwarmConstellation: React.FC<{ events: AgentEvent[]; live: boolean; revealed?: boolean; combo?: FactorCombo | null; progress?: number }>
  = ({ events, live, revealed, combo, progress = 0 }) => {
  const particleRef = useRef<ParticleHandle | null>(null);
  const lastSeq = useRef(-1);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const reduceMotion = useMemo(prefersReduced, []);
  const [offscreen, setOffscreen] = useState(false);
  const [picked, setPicked] = useState<number | string | null>(null);   // 钻入：点击视角节点看其实时事件

  const workerEvents = useMemo(() => events.filter((e) => e.worker != null), [events]);
  const hasWorkers = workerEvents.length > 0;

  // 滚出视口暂停粒子 RAF（与标签页隐藏一起，省 idle 渲染）。
  useEffect(() => {
    const el = wrapRef.current;
    if (!el || typeof IntersectionObserver === 'undefined') return;
    const io = new IntersectionObserver((es) => setOffscreen(!(es[0]?.isIntersecting ?? true)), { threshold: 0 });
    io.observe(el);
    return () => io.disconnect();
  }, [hasWorkers]);

  // 节点：真实出现过的 worker（去重，保持遇见顺序）。数字 1..6 用固定极角（lens1 正上方、可与图例对照）；
  // 否则均匀分布。计数复用 LiveSwarm 累计(result|info)；状态色取最新事件 level（与 EventStream dotClass 同源）。
  const nodes = useMemo<NodeInfo[]>(() => {
    const order: (number | string)[] = [];
    const lanes = new Map<string | number, { count: number; last: AgentEvent }>();
    const names = new Map<string | number, string>();   // worker -> 引擎下发的 Agent 名（含 >6 的副本名）
    for (const e of workerEvents) {
      const w = e.worker as number | string;
      if (!lanes.has(w)) { lanes.set(w, { count: 0, last: e }); order.push(w); }
      const cur = lanes.get(w)!;
      if (e.kind === 'result' || e.kind === 'info') cur.count += 1;
      cur.last = e;
      if (e.worker_name) names.set(w, e.worker_name);
    }
    const allStd = order.every((w) => typeof w === 'number' && w >= 1 && w <= 6);
    const n = order.length;
    // 节点数越多，把环半径外推一点以增加每个节点的弧长间距（缓解拥挤）
    const rNode = n <= 10 ? R_NODE : n <= 18 ? 128 : 136;
    return order.map((w, i) => {
      const angle = allStd ? (-90 + ((w as number) - 1) * 60) : (-90 + (i * 360) / Math.max(1, n));
      const rad = (angle * Math.PI) / 180;
      const ln = lanes.get(w)!;
      return {
        w, name: names.get(w) ?? (typeof w === 'number' ? (LENS_NAME[w] || `工人 ${w}`) : String(w)),
        count: ln.count, last: ln.last, color: LEVEL_COLOR[ln.last.level || ''] || color.accent,
        x: CX + rNode * Math.cos(rad), y: CY + rNode * Math.sin(rad), angle,
      };
    });
  }, [workerEvents]);

  const nodePos = useMemo(() => {
    const m = new Map<string | number, { x: number; y: number }>();
    nodes.forEach((n) => m.set(n.w, { x: n.x, y: n.y }));
    return m;
  }, [nodes]);

  // done 描金：pareto_front[0] 所涉 lens（按 lens 字段或 LENS_NAME 名匹配回 worker）。无则退化为最新 good result 节点。
  const goldWorker = useMemo<number | string | null>(() => {
    const front0 = combo?.pareto_front?.[0];
    if (front0) {
      const lensName = front0.lens;
      if (lensName != null) {
        const byName = nodes.find((nd) => nd.name === lensName || String(nd.w) === String(lensName));
        if (byName) return byName.w;
      }
    }
    for (let i = workerEvents.length - 1; i >= 0; i--) {
      if (workerEvents[i].kind === 'result' && workerEvents[i].level === 'good') return workerEvents[i].worker as number | string;
    }
    return null;
  }, [combo, nodes, workerEvents]);

  // done：直播态由 live 决定；回放态须等揭示到末尾(revealed)，否则结构态(描金★/已完成/外环终值)会在回放首帧
  // 就终态化、与直播逐步推进不一致（评审 major）。
  const done = live ? false : (revealed ?? true);

  // 外环进度：仅在 done 时用 factor_combo 真实轮次(终值)；否则(直播中/回放未完)用父级 phase 进度，保证两态等价进度观感一致。
  const ringFrac = useMemo(() => {
    const maxR = combo?.config?.max_rounds;
    const ran = combo?.rounds?.length;
    if (done && maxR && ran != null) return Math.max(0, Math.min(1, ran / maxR));
    return Math.max(0, Math.min(1, progress));
  }, [done, combo, progress]);

  // 增量发射粒子：仅对 seq > lastSeq 的新 worker 事件；回放重置(events 收缩/尾 seq 回退)时清空。
  // think|tool=扇出(派发)、result|gate|info=扇入(回收)。一事件一颗，发射数=真实事件数。
  useEffect(() => {
    if (workerEvents.length === 0) { lastSeq.current = -1; particleRef.current?.reset(); return; }
    if (lastSeq.current >= 0 && workerEvents[workerEvents.length - 1].seq < lastSeq.current) {
      lastSeq.current = -1; particleRef.current?.reset();   // 回放重置：尾 seq 回退
    }
    for (const e of workerEvents) {
      if (e.seq <= lastSeq.current) continue;
      const pos = nodePos.get(e.worker as number | string);
      if (pos) {
        const fanOut = e.kind === 'think' || e.kind === 'tool';
        const col = fanOut ? color.accent : (LEVEL_COLOR[e.level || ''] || color.good);
        if (fanOut) particleRef.current?.emit({ fx: CX, fy: CY, tx: pos.x, ty: pos.y, color: col });
        else if (e.kind === 'result' || e.kind === 'gate' || e.kind === 'info')
          particleRef.current?.emit({ fx: pos.x, fy: pos.y, tx: CX, ty: CY, color: col });
      }
      lastSeq.current = e.seq;
    }
  }, [workerEvents, nodePos]);

  if (workerEvents.length === 0) return null;   // 优雅退化

  const inflight = !done && (() => {   // 直播或回放未完都视为"在途"，协调者呼吸；done 时静止
    const last = workerEvents[workerEvents.length - 1];
    return last.kind === 'think' || last.kind === 'tool';
  })();
  const lastWorker = workerEvents[workerEvents.length - 1].worker;
  const ringCirc = 2 * Math.PI * R_RING;

  return (
    <div className="cons-wrap" ref={wrapRef} style={{ marginBottom: 14 }}>
      <div className="cons-head">
        <span className="working-dot" style={{ background: done ? color.good : color.accent, animation: done ? 'none' : undefined }} />
        <span style={{ fontWeight: 600 }}>群体编排 · {nodes.length} 个视角 Agent 并行{done ? '（已完成）' : '…'}</span>
        <span className="cons-round mono">{combo?.rounds?.length != null && combo?.config?.max_rounds
          ? `第 ${combo.rounds.length}/${combo.config.max_rounds} 轮` : `${Math.round(ringFrac * 100)}%`}</span>
      </div>
      <svg viewBox="0 0 360 360" className="cons-svg" role="group"
           aria-label={`群体编排：${nodes.length} 个视角 Agent 并行；进度 ${Math.round(ringFrac * 100)}%${(done && goldWorker != null) ? `；最优视角 ${nodes.find((n) => n.w === goldWorker)?.name || ''}` : ''}`}>
        {/* 外环进度弧（−90 起，顺时针） */}
        <circle cx={CX} cy={CY} r={R_RING} fill="none" stroke="var(--separator)" strokeWidth={2} />
        <circle cx={CX} cy={CY} r={R_RING} fill="none" stroke={done ? color.good : color.accent} strokeWidth={3}
                strokeLinecap="round" strokeDasharray={`${ringCirc * ringFrac} ${ringCirc}`}
                transform={`rotate(-90 ${CX} ${CY})`} style={{ transition: reduceMotion ? 'none' : 'stroke-dasharray .5s ease' }} />
        {/* 边：中心→各节点 */}
        <g className="cons-edges">
          {nodes.map((n) => (
            <line key={`e${n.w}`} x1={CX} y1={CY} x2={n.x} y2={n.y} stroke="var(--separator)" strokeWidth={1}
                  opacity={!done && lastWorker === n.w ? 0.6 : 0.28} />
          ))}
        </g>
        <ParticleLayer ref={particleRef} reduceMotion={reduceMotion} paused={offscreen} />
        {/* 视角节点：圆与字号随 agent 数自适应缩放；密集(>14)时标签默认隐藏，仅悬停/选中/最优视角显示 */}
        <g className="cons-nodes">
          {(() => {
            const N = nodes.length;
            const sizeScale = N <= 8 ? 1 : N <= 16 ? 0.82 : 0.66;
            const labelFs = N <= 8 ? 10 : N <= 16 ? 8.5 : 7;
            const dense = N > 14;
            return nodes.map((n, i) => {
              const gold = done && n.w === goldWorker;
              const r = (13 + Math.min(8, n.count)) * sizeScale;
              const active = !done && lastWorker === n.w;
              return (
                <g key={`n${n.w}`} className={`cons-node ${active ? 'cur' : ''} ${gold ? 'gold' : ''} ${picked === n.w ? 'picked' : ''}`} style={{ '--d': `${i * 70}ms`, cursor: 'pointer' } as React.CSSProperties} tabIndex={0}
                   role="button" aria-label={`${n.name}：${n.count} 候选${gold ? '（当前最优视角）' : ''}；点击查看该视角实时事件`}
                   onClick={() => setPicked((p) => (p === n.w ? null : n.w))}
                   onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setPicked((p) => (p === n.w ? null : n.w)); } }}>
                  <title>{`${n.name} · ${n.count} 候选 · ${n.last.title || ''}`}</title>
                  <circle cx={n.x} cy={n.y} r={r} fill={gold ? color.goodSoft : 'var(--surface-2)'}
                          stroke={gold ? color.good : n.color} strokeWidth={gold ? 2.5 : (active ? 2 : 1.4)} />
                  <text x={n.x} y={n.y > CY ? n.y + r + labelFs + 3 : n.y - r - 5} textAnchor="middle" className={`cons-node-label${dense ? ' dense' : ''}`} style={{ fontSize: labelFs }}>{n.name}</text>
                  <text x={n.x} y={n.y + 3.5} textAnchor="middle" className="cons-node-count" style={{ fontSize: labelFs + 1 }}>{n.count}</text>
                </g>
              );
            });
          })()}
        </g>
        {/* 协调者 */}
        <g className={`cons-center ${inflight ? 'cur' : ''}`}>
          <rect x={CX - 30} y={CY - 16} width={60} height={32} rx={9} fill="var(--surface)" stroke={done ? color.good : color.accent} strokeWidth={1.6} />
          <text x={CX} y={CY + 4} textAnchor="middle" className="cons-center-label">协调者</text>
        </g>
      </svg>
      <div className="cons-legend">
        中心=协调者 · 环=视角 Agent · 粒子<span style={{ color: color.accent }}> 出</span>=派发/<span style={{ color: color.good }}>入</span>=回收 · 外环=GRPO 轮次 · ★=最优视角 · 点击节点看该视角实时事件
      </div>
      {picked != null && (() => {
        const pe = workerEvents.filter((e) => e.worker === picked).slice(-20).reverse();
        const pn = nodes.find((nd) => nd.w === picked);
        return (
          <div className="cons-drawer" role="dialog" aria-label={`${pn?.name || picked} 实时事件`} tabIndex={-1}
               onKeyDown={(e) => { if (e.key === 'Escape') setPicked(null); }}>
            <div className="cons-drawer-head">
              <span style={{ fontWeight: 600 }}>{pn?.name || `工人 ${picked}`} · {pn?.count ?? 0} 候选 · 事件 {pe.length}</span>
              <button className="btn-ghost" onClick={() => setPicked(null)} aria-label="关闭">✕</button>
            </div>
            <div className="cons-drawer-body">
              {pe.map((e) => (
                <div key={e.seq} className="cons-drawer-evt">
                  <span className="cons-drawer-kind" style={{ color: LEVEL_COLOR[e.level || ''] || color.accent }}>
                    {e.kind === 'result' ? '▸' : e.kind === 'tool' ? '⚙' : e.kind === 'think' ? '✦' : '·'}
                  </span>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div className="cons-drawer-title">{e.title}</div>
                    {e.metrics && (
                      <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', marginTop: 2 }}>
                        {Object.entries(e.metrics).filter(([, v]) => v != null).slice(0, 3).map(([k, v]) => (
                          <span key={k} className="metric-chip" style={{ fontSize: 10 }}>
                            <span className="mk">{k}</span>
                            <span className="mv">{typeof v === 'number' ? (Math.abs(v) < 1 ? v.toFixed(3) : v.toFixed(2)) : String(v)}</span>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              ))}
              <div style={{ fontSize: 10.5, color: color.textFaint, marginTop: 4 }}>该视角 worker 实时事件序列 · 最近 {pe.length} 条</div>
            </div>
          </div>
        );
      })()}
    </div>
  );
};

export default React.memo(SwarmConstellation);
