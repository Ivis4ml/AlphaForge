// 可见性自适应轮询（Round 12，参考任务-C）：页面可见用 intervalMs，隐藏退避到 hiddenIntervalMs；
// visibilitychange 回到可见时立即拉一次；间隔可为常量或回调（用于"弹层打开/有在途任务时更快"）。返回停止函数。
export interface AdaptivePollOptions {
  poll: () => Promise<void> | void;
  intervalMs: number | (() => number);
  hiddenIntervalMs?: number | (() => number);
  immediate?: boolean;   // 默认 true：挂载即拉一次
  minMs?: number;        // 间隔下限，防误配过频
}

function resolveMs(v: number | (() => number)): number {
  return typeof v === 'function' ? v() : v;
}

function isHidden(): boolean {
  return typeof document !== 'undefined' && document.visibilityState === 'hidden';
}

export function startAdaptivePoll(opts: AdaptivePollOptions): () => void {
  const minMs = opts.minMs ?? 1000;
  let timer: number | undefined;
  let stopped = false;
  let running = false;
  let pendingImmediate = false;   // 在途回前台时记下，poll 结束立刻补刷一次

  const clearTimer = () => { if (timer) { window.clearTimeout(timer); timer = undefined; } };

  const schedule = () => {
    if (stopped) return;
    clearTimer();   // 始终先清旧定时器，杜绝重复定时器（孤儿链）泄漏
    const base = isHidden() ? (opts.hiddenIntervalMs ?? opts.intervalMs) : opts.intervalMs;
    timer = window.setTimeout(tick, Math.max(minMs, resolveMs(base)));
  };

  const tick = async () => {
    if (stopped) return;
    if (running) return;   // 在途时不重排：续期由当前 poll 的 finally 唯一负责（防双定时器）
    running = true;
    clearTimer();
    try {
      await opts.poll();
    } catch {
      // 忽略单次失败，下个周期重试
    } finally {
      running = false;
      if (stopped) return;
      if (pendingImmediate) { pendingImmediate = false; tick(); }   // 兑现"回前台立即刷新"
      else schedule();
    }
  };

  const onVisible = () => {
    if (stopped || document.visibilityState !== 'visible') return;
    if (running) { pendingImmediate = true; return; }   // 在途则标记，完成后立即补刷
    clearTimer();
    tick();
  };

  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onVisible);
  if (opts.immediate !== false) tick(); else schedule();

  return () => {
    stopped = true;
    clearTimer();
    if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisible);
  };
}
