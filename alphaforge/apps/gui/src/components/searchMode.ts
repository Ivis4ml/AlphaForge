// 组合搜索模式检测（Round 10）：单一真相源，供左列过程图与 artifact tab 标签分流。
// 有 combo 产物 → 同时含 comparison.grpo 与 comparison.grpo_mcts 判 both（后端 both run 的 config.search_mode
// 写的是胜者模式而非字面量 'both'，故以对比子项存在性为准）；否则取 config.search_mode（权威）。
// 直播无 combo → 从 worker 事件诚实推断（MCTS emit method="puct"/worker=1；GRPO emit worker=lens.id 1..6）。
import type { AgentEvent, FactorCombo } from '../types';

export type SearchMode = 'grpo' | 'grpo_mcts' | 'both' | 'unknown';
export interface ModeInfo { mode: SearchMode; source: 'config' | 'live-heuristic'; winner?: string }

// both 模式主产物=winner；左列/面板按 winner 决定渲染树还是星座。
export function effectiveMode(info: ModeInfo): 'grpo' | 'grpo_mcts' | 'unknown' {
  if (info.mode === 'both') return info.winner === 'grpo_mcts' ? 'grpo_mcts' : 'grpo';
  if (info.mode === 'grpo' || info.mode === 'grpo_mcts') return info.mode;
  return 'unknown';
}

export function detectSearchMode(events: AgentEvent[], combo?: FactorCombo | null): ModeInfo {
  const cmp = combo?.comparison;
  if (cmp?.grpo && cmp?.grpo_mcts) {   // 两种搜索都跑过 → both（真相源为对比子项，非 config.search_mode）
    return { mode: 'both', source: 'config', winner: cmp.winner };
  }
  const sm = combo?.config?.search_mode;
  if (sm === 'grpo' || sm === 'grpo_mcts') {
    return { mode: sm, source: 'config', winner: cmp?.winner };
  }
  // 直播无 combo：从 worker 事件推断。PUCT 信号优先于多 worker（both 先 GRPO 多 worker 后 MCTS 单 worker，
  // 取最近一次有 method 的事件判定，使进入 MCTS 阶段时左列能切到树/探针）。
  const we = events.filter((e) => e.worker != null);
  if (we.length === 0) return { mode: 'unknown', source: 'live-heuristic' };
  const lastMethod = [...events].reverse().find((e) => e.method === 'puct' || e.method === 'proposer')?.method;
  if (lastMethod === 'puct') return { mode: 'grpo_mcts', source: 'live-heuristic' };   // 当前正处 MCTS 阶段
  const workers = new Set(we.map((e) => e.worker));
  if (workers.size >= 2) return { mode: 'grpo', source: 'live-heuristic' };       // 多 worker → GRPO 并行
  if (events.some((e) => e.method === 'puct')) return { mode: 'grpo_mcts', source: 'live-heuristic' };  // 出现过 PUCT 信号 → MCTS
  return { mode: 'unknown', source: 'live-heuristic' };   // 单 worker 且无 PUCT 信号：不武断（早期 GRPO 可能仅 1 worker 已发）
}
