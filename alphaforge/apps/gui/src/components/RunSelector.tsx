// 运行选择器（Round 12，参考任务-C 升级为弹层）：在途任务可见（运行中/排队/失败徽章）、搜索、键盘导航、
// 可见性自适应轮询（弹层打开或有在途任务时更勤、隐藏退避）、请求序号防竞态、a11y。数据源 /api/runs
// 已在 R15 由 _runs_with_jobs 合并在途 job，故无需额外 getJobs。始终保留 selectedRunId 占位项，切走可切回。
import React, { useDeferredValue, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { getRuns } from '../api';
import type { RunSummary } from '../types';
import { startAdaptivePoll } from '../livePolling';

interface RunSelectorProps {
  selectedRunId: string;
  onSelect: (runId: string) => void;
}

const ACTIVE_STATUS = new Set(['running', 'queued', 'cancel_requested']);

type StatusMeta = { dot: string; label: string; cls: string } | null;
function statusMeta(r: RunSummary): StatusMeta {
  if (r.running || r.status === 'running') return { dot: '●', label: '运行中', cls: 'running' };
  if (r.status === 'queued') return { dot: '◔', label: '排队', cls: 'queued' };
  if (r.status === 'cancel_requested') return { dot: '◑', label: '取消中', cls: 'queued' };
  if (r.status === 'error') return { dot: '✕', label: '失败', cls: 'error' };
  if (r.status === 'cancelled') return { dot: '⊘', label: '已取消', cls: 'cancelled' };
  return null;   // done / 已完成：不加状态前缀
}

const VERDICT_META: Record<string, { label: string; cls: string }> = {
  pass: { label: '通过', cls: 'pass' }, watch: { label: '观察', cls: 'watch' }, fail: { label: '阻断', cls: 'fail' },
};

function runTitle(r: RunSummary): string {
  const t = r.title || (r.range ? `${r.run_id} · ${r.range[0]}→${r.range[1]}` : r.run_id);
  return t.replace(/^运行中 · /, '');   // 服务端给在途任务标题加了"运行中 · "，状态已由 ● 徽章表达，去重
}

function searchText(r: RunSummary): string {
  const sm = statusMeta(r);
  const vm = r.advisor_verdict ? VERDICT_META[r.advisor_verdict] : null;
  return [r.run_id, r.title, r.kind, r.range?.join(' '), sm?.label, r.advisor_verdict, vm?.label, r.created]
    .filter(Boolean).join(' ').toLowerCase();   // 同时含英文枚举与中文裁决标签，两种都能搜
}

const RunSelector: React.FC<RunSelectorProps> = ({ selectedRunId, onSelect }) => {
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const deferredQuery = useDeferredValue(query);

  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const seqRef = useRef(0);
  const openRef = useRef(open);
  const runsRef = useRef(runs);
  openRef.current = open;
  runsRef.current = runs;

  // 弹层经 portal 渲染到 document.body 并 fixed 定位，规避顶部 status-bar 的 overflow 裁剪
  // （overflow-x:auto 会按规范把 overflow-y 也算作裁剪，导致绝对定位的下拉被截成一条缝——
  //  这是从原 mfa 继承的既有缺陷：点了搜索栏没有下拉）。
  const [anchor, setAnchor] = useState<{ top: number; left: number; width: number } | null>(null);
  const place = () => {
    const el = triggerRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    setAnchor({ top: r.bottom + 6, left: r.left, width: r.width });
  };
  const openPop = () => { place(); setOpen(true); };

  // 可见性自适应轮询 + 请求序号防竞态
  useEffect(() => {
    let alive = true;
    const poll = async () => {
      const my = ++seqRef.current;
      const rs = await getRuns();
      if (!alive || my !== seqRef.current) return;   // 后发先至/已卸载丢弃
      if (rs.length === 0 && runsRef.current.length > 0) return;   // 瞬时失败/断网时 getRuns 回退 []，保留旧列表不清空在途可见性
      setRuns(rs);
    };
    const hasActive = () => runsRef.current.some((r) => r.running || ACTIVE_STATUS.has(r.status || ''));
    const interval = () => (openRef.current ? 6000 : hasActive() ? 4000 : 30000);
    const stop = startAdaptivePoll({
      poll,
      intervalMs: interval,
      hiddenIntervalMs: () => interval() * 4,
      immediate: true,
    });
    return () => { alive = false; stop(); };
  }, []);

  // 弹层外点关闭（弹层已 portal 到 body，故需同时排除 popRef，否则点弹层内即被判为外点而关闭）
  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (rootRef.current?.contains(t) || popRef.current?.contains(t)) return;
      setOpen(false); setQuery('');
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open]);

  // 打开时随祖先滚动 / 窗口缩放重新定位（fixed 弹层跟随触发器）
  useEffect(() => {
    if (!open) return undefined;
    const onMove = () => place();
    window.addEventListener('resize', onMove);
    window.addEventListener('scroll', onMove, true);   // capture：兼顾内层可滚动祖先
    return () => {
      window.removeEventListener('resize', onMove);
      window.removeEventListener('scroll', onMove, true);
    };
  }, [open]);

  // 打开时聚焦搜索框
  useEffect(() => {
    if (open) {
      const t = window.setTimeout(() => inputRef.current?.focus(), 0);
      return () => window.clearTimeout(t);
    }
    return undefined;
  }, [open]);

  const options = useMemo(() => {
    let list = runs;
    if (selectedRunId && !runs.some((r) => r.run_id === selectedRunId)) {
      list = [{ run_id: selectedRunId, title: selectedRunId } as RunSummary, ...runs];   // 占位项：切走可切回
    }
    const q = deferredQuery.trim().toLowerCase();
    if (q) return list.filter((r) => searchText(r).includes(q)).slice(0, 80);
    const head = list.slice(0, 60);
    // 选中项排序在 60 名之后被截断时仍前置保留，避免"切走切不回"且 active 无处标注
    if (selectedRunId && !head.some((r) => r.run_id === selectedRunId)) {
      const sel = list.find((r) => r.run_id === selectedRunId);
      if (sel) return [sel, ...head.slice(0, 59)];
    }
    return head;
  }, [runs, selectedRunId, deferredQuery]);

  itemRefs.current = [];

  const current = runs.find((r) => r.run_id === selectedRunId)
    || (selectedRunId ? ({ run_id: selectedRunId, title: selectedRunId } as RunSummary) : undefined);
  const curStatus = current ? statusMeta(current) : null;

  const closeRefocus = () => { setOpen(false); setQuery(''); triggerRef.current?.focus(); };
  const pick = (id: string) => { onSelect(id); setOpen(false); setQuery(''); triggerRef.current?.focus(); };
  const focusItem = (i: number) => {
    const n = options.length;
    if (!n) return;
    itemRefs.current[((i % n) + n) % n]?.focus();
  };

  return (
    <div className="run-picker" ref={rootRef}>
      <button
        ref={triggerRef}
        type="button"
        className="run-picker-trigger"
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => { if (open) { setOpen(false); setQuery(''); } else openPop(); }}
        onKeyDown={(e) => { if (e.key === 'ArrowDown') { e.preventDefault(); openPop(); } }}
        title={current ? runTitle(current) : '选择运行'}
      >
        {curStatus && <span className={`rp-dot ${curStatus.cls}`}>{curStatus.dot}</span>}
        <span className="run-picker-trigger-label">{current ? runTitle(current) : (selectedRunId || '暂无运行')}</span>
        <span className="run-picker-caret">▾</span>
      </button>

      {open && createPortal(
        <div
          className="run-picker-pop"
          role="dialog"
          aria-label="选择运行"
          ref={popRef}
          style={anchor ? { position: 'fixed', top: anchor.top, left: anchor.left } : undefined}
        >
          <input
            ref={inputRef}
            className="run-picker-search"
            placeholder="搜索运行 / 状态 / 区间…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="搜索运行"
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown') { e.preventDefault(); focusItem(0); }
              else if (e.key === 'Escape') { e.preventDefault(); closeRefocus(); }
            }}
          />
          <div className="run-picker-list" role="listbox" aria-label="运行列表">
            {options.length === 0 ? (
              <div className="run-picker-empty">{query ? '无匹配运行' : '暂无运行'}</div>
            ) : options.map((r, i) => {
              const sm = statusMeta(r);
              const vm = r.advisor_verdict ? VERDICT_META[r.advisor_verdict] : null;
              const active = r.run_id === selectedRunId;
              return (
                <button
                  key={r.run_id}
                  ref={(el) => { itemRefs.current[i] = el; }}
                  type="button"
                  role="option"
                  aria-selected={active}
                  aria-setsize={options.length}
                  aria-posinset={i + 1}
                  className={`run-picker-item ${active ? 'active' : ''}`}
                  aria-current={active ? 'true' : undefined}
                  onClick={() => pick(r.run_id)}
                  onKeyDown={(e) => {
                    if (e.key === 'ArrowDown') { e.preventDefault(); focusItem(i + 1); }
                    else if (e.key === 'ArrowUp') { e.preventDefault(); if (i === 0) inputRef.current?.focus(); else focusItem(i - 1); }
                    else if (e.key === 'Escape') { e.preventDefault(); closeRefocus(); }
                    else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(r.run_id); }
                  }}
                >
                  <span className="run-picker-item-main">
                    {sm && <span className={`rp-dot ${sm.cls}`}>{sm.dot}</span>}
                    <span className="run-picker-item-title">{runTitle(r)}</span>
                    {vm && <span className={`rp-verdict ${vm.cls}`}>{vm.label}{r.advisor_score != null ? ` ${r.advisor_score}` : ''}</span>}
                  </span>
                  {(sm || r.created) && (
                    <span className="run-picker-item-sub">
                      {sm ? sm.label : (r.created ? r.created.replace('T', ' ').slice(0, 16) : '')}
                      {sm && r.created ? ` · ${r.created.replace('T', ' ').slice(0, 16)}` : ''}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>,
        document.body,
      )}
    </div>
  );
};

export default RunSelector;
