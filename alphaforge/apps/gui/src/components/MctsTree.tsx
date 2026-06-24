// MCTS 探索树（Round 10）：区别于 GRPO 的并行扇出星座，用【自上而下生长的"探索因子链前缀树"】表达
// 单搜索器树搜索（选择→扩展加因子→评估 blended_value→回传）。诚实底线：MCTS 的 PUCT 树未持久化
// （group_search 每轮 root=None 丢弃），故本树由产物中【评估过的因子链】去重构造，节点只展示真实可数的量
// （最优 net_sharpe 着色、含该前缀的候选条数），绝不绘制 PUCT 访问次数 N / 价值 W / UCB。
// 边生长用 SVG pathLength=1 + stroke-dashoffset CSS 过渡（无需 RAF/测长），reduced-motion 由全局规则降为静态。
// 前缀过多时按最优净Sharpe 保留高分子树（最优链与其祖先永不截断），并在 hint/脚注如实标注"已显示 N/M 前缀"，不静默假装全树。
import React, { useEffect, useMemo, useRef, useState } from 'react';
import type { AgentEvent, ComboRound, ComboCandidate, FactorCombo } from '../types';
import { Card } from './ui';
import RewardCurve from './RewardCurve';
import { color, fmt } from '../theme';

function reward(c: { net_sharpe?: number | null; net_oos_ic?: number | null }): number | null {
  if (c.net_sharpe != null) return c.net_sharpe;
  if (c.net_oos_ic != null) return c.net_oos_ic * 100;
  return null;
}
function sharpeColor(s: number | null): string {
  if (s == null) return color.textFaint;
  if (s >= 0.5) return color.good;
  if (s > 0) return color.accent;
  return color.textFaint;
}

type RoundCand = ComboRound['candidates'][number];   // 逐轮候选 brief（id/factors/net_sharpe/net_oos_ic/advantage 等）
interface NodeCand { c: RoundCand; round: number }
interface TNode {
  key: string; factor: string | null; depth: number; children: TNode[];
  best: number | null; count: number; introRound: number; x: number; y: number; gold: boolean;
  cands: NodeCand[];   // 经过该前缀的候选（供点击节点查看"这片在做什么"）
}

const COL = 78, ROW = 70, PAD = 26, MAX_NODES = 140;

function buildTree(rounds: ComboRound[], front: ComboCandidate[]) {
  const root: TNode = { key: '', factor: null, depth: 0, children: [], best: null, count: 0, introRound: 0, x: 0, y: 0, gold: false, cands: [] };
  const map = new Map<string, TNode>([['', root]]);
  // 第一遍：全量建树（不设上限），保证统计与最优链完整
  rounds.forEach((r, ri) => {
    (r.candidates ?? []).forEach((c) => {
      const fs = [...(c.factors ?? [])].sort();   // 按 factor_id 字典序聚合前缀（非扩展时序，见 caveat）
      const rw = reward(c);
      let prefix = '', parentKey = '';
      for (let di = 0; di < fs.length; di++) {
        prefix = prefix ? `${prefix}|${fs[di]}` : fs[di];
        let node = map.get(prefix);
        if (!node) {
          node = { key: prefix, factor: fs[di], depth: di + 1, children: [], best: null, count: 0, introRound: ri, x: 0, y: 0, gold: false, cands: [] };
          map.get(parentKey)!.children.push(node);
          map.set(prefix, node);
        }
        node.count += 1;
        if (rw != null && (node.best == null || rw > node.best)) node.best = rw;
        node.cands.push({ c, round: ri });   // 记下经过此前缀的候选，供节点钻入
        parentKey = prefix;
      }
    });
  });
  const totalPrefixes = map.size - 1;   // 不含根

  // 最优链描金：pareto_front[0] 的因子链（同排序约定）
  const goldKeys: string[] = [];
  if (front[0]?.factors) {
    let pk = '';
    for (const f of [...front[0].factors].sort()) {
      pk = pk ? `${pk}|${f}` : f;
      const n = map.get(pk); if (n) { n.gold = true; goldKeys.push(pk); }
    }
  }

  // 第二遍：节点上限时按最优净Sharpe 保留高分子树（非按插入顺序丢弃），并保证最优链与其祖先永不被截断。
  const keep = new Set<string>(['']);
  const addChain = (key: string) => {
    const chain: string[] = [];
    let k = key;
    while (k && !keep.has(k)) { chain.push(k); const i = k.lastIndexOf('|'); k = i < 0 ? '' : k.slice(0, i); }
    for (let j = chain.length - 1; j >= 0; j--) keep.add(chain[j]);   // 从浅到深加入，保证祖先先在
  };
  goldKeys.forEach(addChain);   // 描金链无条件保留
  const ranked = [...map.values()]
    .filter((nd) => nd.depth > 0 && !keep.has(nd.key))
    .sort((a, b) => (b.best ?? -1e9) - (a.best ?? -1e9) || a.key.localeCompare(b.key));
  for (const nd of ranked) { if (keep.size > MAX_NODES) break; addChain(nd.key); }
  const truncated = keep.size - 1 < totalPrefixes;
  if (truncated) map.forEach((nd) => { nd.children = nd.children.filter((c) => keep.has(c.key)); });

  // tidy-tree 两遍：叶子分配 x 槽，内部节点 x=子均值；y=depth·ROW
  let leaf = 0;
  const assign = (n: TNode) => {
    n.children.sort((a, b) => (b.best ?? -1e9) - (a.best ?? -1e9) || a.key.localeCompare(b.key));
    if (!n.children.length) { n.x = leaf++ * COL; } else { n.children.forEach(assign); n.x = (n.children[0].x + n.children[n.children.length - 1].x) / 2; }
    n.y = n.depth * ROW;
  };
  assign(root);
  const nodes: TNode[] = [];
  const walk = (n: TNode) => { nodes.push(n); n.children.forEach(walk); };
  walk(root);
  const w = Math.max(COL, leaf * COL), h = (Math.max(...nodes.map((n) => n.depth)) + 1) * ROW;
  return { root, nodes, w, h, totalPrefixes, shownPrefixes: keep.size - 1, truncated };
}

// ---- 直播态：单搜索器"深度探针"（无产物时）。计数来自事件，展示深度为最后一条 MCTS 候选标题
// （group_search emit `组合 a+b+c`）的因子个数估计，仅作示意，不据标题重建任何结构。----
const LiveProbe: React.FC<{ events: AgentEvent[] }> = ({ events }) => {
  const mcts = events.filter((e) => e.worker === 1 && (e.kind === 'result' || e.kind === 'info'));
  const rounds = events.filter((e) => e.method === 'puct').length;
  const k = mcts.length;
  const depth = Math.min(5, ((mcts[mcts.length - 1]?.title || '').split('+').length) || 1);   // 最新组合的因子数（标题估计）
  return (
    <Card pad style={{ marginBottom: 16 }} title="MCTS · 单搜索器树搜索（直播）" hint={`已评估 ${k} 个组合`}>
      <div style={{ fontSize: 12, color: color.textFaint, marginBottom: 12, lineHeight: 1.6 }}>
        MCTS 是<b>单搜索器</b>沿最优前缀深入（选择→扩展加因子→评估→回传），非 GRPO 的多视角并行。完整探索树在运行结束后于右侧产物展开。
      </div>
      <svg viewBox="0 0 240 200" style={{ width: '100%', maxHeight: 200 }} role="img" aria-label={`MCTS 单搜索器，已评估 ${k} 个组合，第 ${rounds} 轮`}>
        <line x1="120" y1="20" x2="120" y2={20 + depth * 34} stroke="var(--separator)" strokeWidth={2} />
        {Array.from({ length: depth + 1 }).map((_, i) => (
          <circle key={i} cx={120} cy={20 + i * 34} r={i === 0 ? 13 : 8}
                  fill={i === 0 ? 'var(--surface)' : 'var(--surface-2)'} stroke={i === depth ? color.accent : 'var(--separator-strong)'} strokeWidth={i === depth ? 2 : 1.2} />
        ))}
        <circle className="mcts-probe" cx={120} cy={20 + depth * 34} r={4} fill={color.accent} />
        <text x={120} y={16} textAnchor="middle" style={{ fontSize: 10, fill: 'var(--label-secondary)' }}>搜索器</text>
      </svg>
      <div style={{ display: 'flex', gap: 12, fontSize: 11.5, color: color.textMuted, justifyContent: 'center', marginTop: 6 }}>
        <span className="mono">第 {rounds} 轮</span><span className="mono">已评估 {k} 组合</span><span style={{ color: color.textFaint }}>最新组合 {depth} 因子</span>
      </div>
    </Card>
  );
};

const MctsTree: React.FC<{ combo?: FactorCombo | null; events?: AgentEvent[]; live?: boolean; compact?: boolean }>
  = ({ combo, events = [], live = false, compact = false }) => {
  const rounds = combo?.rounds ?? [];
  const front = combo?.pareto_front ?? [];
  const hasTree = rounds.length > 0 && rounds.some((r) => (r.candidates ?? []).length > 0);

  const tree = useMemo(() => (hasTree ? buildTree(rounds, front) : null), [hasTree, rounds, front]);

  const [showTree, setShowTree] = useState(false);   // 完整探索树：默认收起（主视图给可读的最优链脊柱）
  const [replayKey, setReplayKey] = useState(0);      // 脊柱重播动画
  const [selected, setSelected] = useState<string | null>(null);   // 完整树里钻入的节点
  const [k, setK] = useState(1);
  const [dragging, setDragging] = useState(false);
  const stageRef = useRef<HTMLDivElement>(null);
  const drawerRef = useRef<HTMLDivElement>(null);
  const drag = useRef<{ x: number; y: number; sl: number; st: number; moved: boolean } | null>(null);
  const lastMoved = useRef(false);
  const n = rounds.length;

  const resetKey = `${n}|${front[0]?.id ?? ''}`;
  useEffect(() => { setShowTree(false); setSelected(null); setReplayKey(0); }, [resetKey]);   // 切换运行：回到默认脊柱视图（脊柱只在挂载/重播时动一次，不自动循环，避免回放时反复重播）
  useEffect(() => { if (selected) drawerRef.current?.focus(); }, [selected]);
  // 仅在展开完整树时挂滚轮缩放（捏合/Ctrl+滚轮缩放；普通双指走原生平移）
  useEffect(() => {
    if (!showTree) return undefined;
    const el = stageRef.current;
    if (!el) return undefined;
    const onWheel = (e: WheelEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return;
      e.preventDefault();
      setK((v) => Math.max(0.2, Math.min(3, v * (e.deltaY < 0 ? 1.12 : 1 / 1.12))));
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [showTree]);
  // 展开完整树时自动适应进视口并居中根
  useEffect(() => {
    if (!showTree || !tree) return undefined;
    const vbw = tree.w + PAD * 2, vbh = tree.h + PAD * 2;
    const id = window.requestAnimationFrame(() => {
      const el = stageRef.current; if (!el) return;
      const fk = Math.max(0.2, Math.min(1, Math.min((el.clientWidth - 24) / vbw, (el.clientHeight - 24) / vbh)));
      setK(fk);
      window.requestAnimationFrame(() => {
        const el2 = stageRef.current; if (!el2) return;
        el2.scrollLeft = Math.max(0, (tree.root.x + PAD) * fk - el2.clientWidth / 2);
        el2.scrollTop = 0;
      });
    });
    return () => window.cancelAnimationFrame(id);
  }, [showTree, tree]);

  if (!hasTree) return live ? <LiveProbe events={events} /> : null;

  const t = tree!;
  const byKey = new Map(t.nodes.map((nd) => [nd.key, nd]));
  const parentOf = (key: string) => { const i = key.lastIndexOf('|'); return i < 0 ? '' : key.slice(0, i); };
  const maxDepth = Math.max(...t.nodes.map((nd) => nd.depth));
  const vbW = t.w + PAD * 2;
  const vbH = t.h + PAD * 2;
  const vb = `${-PAD} ${-PAD} ${vbW} ${vbH}`;

  // ---- 主视图：最优因子链"脊柱"（单搜索器沿最优前缀逐步加因子；大而可读，不需缩放/滚动）----
  const goldChain = front[0]?.factors ? [...front[0].factors].sort() : [];
  const spine = goldChain.map((f, i) => {
    const key = goldChain.slice(0, i + 1).join('|');
    const nd = byKey.get(key);
    return { factor: f, best: nd?.best ?? null, count: nd?.count ?? 0 };
  });
  const candEvaluated = rounds.reduce((s, r) => s + (r.candidates?.length || 0), 0);

  const spineEl = (
    <div className="mcts-spine" key={replayKey} role="group" aria-label={`最优因子链：${goldChain.join(' + ') || '—'}`}>
      <div className="mcts-spine-node searcher" style={{ ['--d' as string]: '0ms' } as React.CSSProperties}>
        <div className="msn-icon">⌖</div>
        <div className="msn-factor">搜索器</div>
      </div>
      {spine.map((s, i) => {
        const leaf = i === spine.length - 1;
        return (
          <React.Fragment key={s.factor}>
            <span className="mcts-spine-arrow" style={{ ['--d' as string]: `${i * 240 + 120}ms` } as React.CSSProperties}>→</span>
            <div className={`mcts-spine-node ${leaf ? 'leaf' : ''}`} style={{ ['--d' as string]: `${i * 240 + 240}ms` } as React.CSSProperties}
                 title={`${s.factor}\n经此前缀最优净Sharpe ${fmt(s.best, 2)} · 候选 ${s.count} 条`}>
              <div className="msn-factor">{(s.factor || '').replace(/_/g, ' ')}{leaf ? ' ★' : ''}</div>
              <div className="msn-metric">净Sharpe {fmt(s.best, 2)}</div>
            </div>
          </React.Fragment>
        );
      })}
      {spine.length === 0 && <div style={{ fontSize: 13, color: color.textMuted }}>该运行未形成最优因子链。</div>}
    </div>
  );

  // 紧凑模式（主流程列）：只放一行 MCTS 摘要（最优链 + 统计 + 脉冲搜索器点），不重复脊柱/大树；
  // 完整脊柱动画、reward 曲线、可展开探索树、逐节点明细全部只在右侧「组合构建」产物里，主流程不再重复。
  if (compact) {
    const leaf = spine[spine.length - 1];
    return (
      <Card pad style={{ marginBottom: 16 }} title="MCTS · 单搜索器树搜索"
        hint={`${n} 轮 · 评估 ${candEvaluated} 组合 · 前沿 ${front.length}`}>
        <div className="mcts-mini">
          <span className="mcts-mini-dot" aria-hidden>⌖</span>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 12.5, color: color.text, lineHeight: 1.6 }}>
              单搜索器沿最优前缀深入，当选最优链：
              <b className="mono" style={{ color: color.good }}> {goldChain.map((f) => f.replace(/_/g, ' ')).join(' → ') || '—'}</b>
              {leaf?.best != null && <span style={{ color: color.textMuted }}>（净Sharpe {fmt(leaf.best, 2)}）</span>}
            </div>
            <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 4 }}>完整探索树、reward 曲线、逐节点明细见右侧「组合构建」产物。</div>
          </div>
        </div>
      </Card>
    );
  }

  const zoom = (f: number) => setK((v) => Math.max(0.2, Math.min(3, v * f)));
  const recenter = (kk = k) => {
    const el = stageRef.current; if (!el) return;
    el.scrollLeft = Math.max(0, (t.root.x + PAD) * kk - el.clientWidth / 2);
    el.scrollTop = 0;
  };
  const reset = () => { setK(1); window.requestAnimationFrame(() => recenter(1)); };
  const onDown = (e: React.MouseEvent) => {
    const el = stageRef.current;
    drag.current = { x: e.clientX, y: e.clientY, sl: el?.scrollLeft || 0, st: el?.scrollTop || 0, moved: false };
    setDragging(true);
  };
  const onMove = (e: React.MouseEvent) => {
    const d = drag.current, el = stageRef.current;
    if (!d || !el) return;
    const dx = e.clientX - d.x, dy = e.clientY - d.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true;
    el.scrollLeft = d.sl - dx; el.scrollTop = d.st - dy;
  };
  const onUp = () => { lastMoved.current = !!drag.current?.moved; drag.current = null; setDragging(false); };

  const sel = selected ? byKey.get(selected) || null : null;
  const selCands = sel ? [...sel.cands].sort((a, b) => (reward(b.c) ?? -1e9) - (reward(a.c) ?? -1e9)).slice(0, 8) : [];

  return (
    <Card pad style={{ marginBottom: 16 }}
      title="MCTS · 单搜索器树搜索"
      hint={`${n} 轮 · 评估 ${candEvaluated} 组合 · 前沿 ${front.length}`}>
      {/* 主视图：最优因子链脊柱（大而可读；动画沿链逐段长出） */}
      <div style={{ fontSize: 12, color: color.textFaint, marginBottom: 10, lineHeight: 1.6 }}>
        单搜索器沿最优前缀深入：从搜索器起，每步加入一个因子、评估净Sharpe、保留最优，逐步逼近当选最优链。
      </div>
      {spineEl}
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 10, flexWrap: 'wrap' }}>
        <button className="btn-ghost" onClick={() => setReplayKey((x) => x + 1)} title="重新播放沿最优链的逐段生长动画">▶ 重播生长</button>
        <span style={{ fontSize: 11.5, color: color.textFaint }}>
          上方=搜索选出的最优因子链；想看探索过的所有分支，展开下方完整树。
        </span>
      </div>

      {/* 迭代 reward 曲线（随轮次的搜索进展） */}
      <div style={{ marginTop: 16 }}>
        <div style={{ fontSize: 12, color: color.textMuted, marginBottom: 4 }}>迭代 reward 曲线（随搜索推进）</div>
        <RewardCurve rounds={rounds} />
      </div>

      {/* 完整探索树：默认收起（避免大画布占位），展开给可缩放/可钻入的全貌 */}
      <button className="btn-ghost" style={{ marginTop: 14 }} onClick={() => setShowTree((s) => !s)} aria-expanded={showTree}>
        {showTree ? '▾ 收起完整探索树' : `▸ 展开完整探索树（${t.shownPrefixes}${t.truncated ? `/${t.totalPrefixes}` : ''} 前缀）`}
      </button>

      {showTree && (
        <>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, margin: '10px 0', flexWrap: 'wrap' }}>
            <span className="mcts-zoom-group">
              <button className="btn-ghost" onClick={() => zoom(1 / 1.25)} aria-label="缩小">－</button>
              <span className="mono" style={{ fontSize: 11, color: color.textMuted, minWidth: 38, textAlign: 'center' }}>{Math.round(k * 100)}%</span>
              <button className="btn-ghost" onClick={() => zoom(1.25)} aria-label="放大">＋</button>
              <button className="btn-ghost" onClick={reset} aria-label="复位到 100%">100%</button>
            </span>
            <span style={{ fontSize: 11.5, color: color.textFaint, flex: 1, minWidth: 160 }}>
              拖拽/双指平移 · 捏合或 Ctrl+滚轮缩放 · 点击节点看该片在搜什么 · ★=当选最优链
            </span>
          </div>
          <div className="mcts-stage" ref={stageRef}
               style={{ height: 420, overflow: 'auto', borderRadius: 12, border: '0.5px solid var(--separator)', background: 'var(--surface-2)', cursor: dragging ? 'grabbing' : 'grab' }}
               onMouseDown={onDown} onMouseMove={onMove} onMouseUp={onUp} onMouseLeave={onUp}>
            <svg viewBox={vb} width={Math.round(vbW * k)} height={Math.round(vbH * k)} role="group"
                 style={{ display: 'block', touchAction: 'none' }}
                 aria-label={`探索因子链前缀树：${t.nodes.length - 1} 个前缀节点，最深 ${maxDepth} 层`}>
              <g>
                {t.nodes.filter((nd) => nd.depth > 0).map((nd) => {
                  const p = byKey.get(parentOf(nd.key)); if (!p) return null;
                  const d = `M ${p.x} ${p.y} C ${p.x} ${(p.y + nd.y) / 2} ${nd.x} ${(p.y + nd.y) / 2} ${nd.x} ${nd.y}`;
                  return <path key={`e${nd.key}`} d={d} fill="none" stroke={nd.gold ? color.good : 'var(--separator-strong)'} strokeWidth={nd.gold ? 2.2 : 1.2} />;
                })}
                {t.nodes.map((nd) => {
                  if (nd.depth === 0) {
                    return (
                      <g key="root" className="mcts-node">
                        <rect x={nd.x - 28} y={nd.y - 14} width={56} height={28} rx={9} fill="var(--surface)" stroke={color.accent} strokeWidth={1.4} />
                        <text x={nd.x} y={nd.y + 4} textAnchor="middle" style={{ fontSize: 11, fill: 'var(--label)' }}>搜索器</text>
                      </g>
                    );
                  }
                  const r = 7 + Math.min(7, Math.log2(1 + nd.count) * 1.9);
                  const isSel = nd.key === selected;
                  return (
                    <g key={nd.key} className={`mcts-node ${nd.gold ? 'gold' : ''} ${isSel ? 'picked' : ''}`} style={{ cursor: 'pointer' }} tabIndex={0}
                       role="button" aria-label={`${nd.factor}：含该前缀候选 ${nd.count} 个，最优净Sharpe ${fmt(nd.best, 2)}；点击查看明细`}
                       onClick={() => { if (lastMoved.current) { lastMoved.current = false; return; } setSelected((s) => (s === nd.key ? null : nd.key)); }}
                       onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelected((s) => (s === nd.key ? null : nd.key)); } }}>
                      <title>{`${nd.key.replace(/\|/g, ' + ')}\n含此前缀候选 ${nd.count} 个 · 最优净Sharpe ${fmt(nd.best, 2)}${nd.gold ? ' · ★最优链' : ''}`}</title>
                      <circle cx={nd.x} cy={nd.y} r={r} fill={nd.gold ? color.goodSoft : 'var(--surface)'} stroke={nd.gold ? color.good : sharpeColor(nd.best)} strokeWidth={isSel ? 3 : nd.gold ? 2.4 : 1.4} />
                      {(nd.depth <= 2 || isSel || nd.gold) && <text x={nd.x} y={nd.y - r - 5} textAnchor="middle" style={{ fontSize: 10, fill: nd.gold ? color.good : 'var(--label-tertiary)', pointerEvents: 'none' }}>{(nd.factor || '').replace(/_/g, ' ')}{nd.gold ? ' ★' : ''}</text>}
                    </g>
                  );
                })}
              </g>
            </svg>
          </div>

          {sel && (
            <div className="mcts-drawer" role="dialog" aria-label="节点明细" tabIndex={-1} ref={drawerRef}
                 onKeyDown={(e) => { if (e.key === 'Escape') setSelected(null); }}>
              <div className="mcts-drawer-head">
                <span style={{ fontWeight: 600 }}>{sel.key.split('|').map((f) => f.replace(/_/g, ' ')).join(' + ')}{sel.gold ? ' ★最优链' : ''}</span>
                <button className="btn-ghost" onClick={() => setSelected(null)} aria-label="关闭">✕</button>
              </div>
              <div className="mcts-drawer-stats">
                <span>深度 <b>{sel.depth}</b> 因子</span>
                <span>含该前缀候选 <b>{sel.count}</b> 条</span>
                <span>最优净Sharpe <b style={{ color: (sel.best ?? 0) >= 0 ? color.good : color.bad }}>{fmt(sel.best, 2)}</b></span>
              </div>
              <div className="mcts-drawer-body">
                {selCands.map(({ c, round }, i) => (
                  <div key={`${c.id || ''}-${round}-${i}`} className="mcts-cand">
                    <span className="mcts-cand-rank mono">{i + 1}</span>
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div className="mcts-cand-factors mono">{c.factors.join(' + ')}{c.lens && c.lens !== 'MCTS' ? ` · ${c.lens}` : ''}</div>
                      <div className="mcts-cand-metrics">
                        <span>净Sharpe <b style={{ color: (c.net_sharpe ?? 0) >= 0 ? color.good : color.bad }}>{c.net_sharpe != null ? fmt(c.net_sharpe, 2) : '—'}</b></span>
                        {c.net_oos_ic != null && <span>净OOS IC {fmt(c.net_oos_ic, 4)}</span>}
                        {c.advantage != null && <span>优势 {fmt(c.advantage, 2)}</span>}
                        {c.valid === false && <span className="warn">未过门控</span>}
                        <span style={{ color: color.textFaint }}>第{round}轮</span>
                      </div>
                    </div>
                  </div>
                ))}
                <div style={{ fontSize: 10.5, color: color.textFaint, marginTop: 4 }}>该前缀下评估过的组合 · 按净Sharpe 取前 {selCands.length} 条（叶子=完整因子链）。</div>
              </div>
            </div>
          )}

          <div style={{ fontSize: 10.5, color: color.textFaint, lineHeight: 1.6, marginTop: 8 }}>
            节点=探索过的因子链前缀（按 factor_id 排序聚合）· 颜色=经该前缀最优净Sharpe · 大小=含此前缀的<b>候选条数</b>（非 PUCT 访问次数 N）· ★=最优链。
            {t.truncated && <> 为可读性仅展示分值最高的 <b>{t.shownPrefixes}/{t.totalPrefixes}</b> 个前缀（最优链保留）。</>}
            本树由产物中评估过的组合去重构造，<b>非引擎内部 PUCT 访问树</b>。
          </div>
        </>
      )}
    </Card>
  );
};

export default MctsTree;
