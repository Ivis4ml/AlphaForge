// 全局推理展开偏好（Round 14）：compact=默认折叠长推理 / expanded=默认展开；持久化到 localStorage。
import { useCallback, useState } from 'react';
import { readStorage, writeStorage } from '../storage';

export type ReasoningMode = 'compact' | 'expanded';
const KEY = 'mfa-reasoning-mode';

export function useReasoningMode(def: ReasoningMode = 'compact'): [ReasoningMode, (m: ReasoningMode) => void] {
  const [mode, setModeState] = useState<ReasoningMode>(() => (readStorage(KEY, def) === 'expanded' ? 'expanded' : 'compact'));
  const setMode = useCallback((m: ReasoningMode) => { setModeState(m); writeStorage(KEY, m); }, []);
  return [mode, setMode];
}
