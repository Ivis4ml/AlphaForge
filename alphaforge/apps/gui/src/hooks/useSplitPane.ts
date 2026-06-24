import { useRef, useState } from 'react';

// 可复用的左右分栏拖拽逻辑：返回当前比例、容器 ref、拖拽起始处理器；比例持久化到 localStorage。
export function useSplitPane(opts: { key: string; initial?: number; min?: number; max?: number }) {
  const { key, initial = 0.46, min = 0.25, max = 0.7 } = opts;
  const ref = useRef<HTMLDivElement>(null);
  const [ratio, setRatio] = useState<number>(() => {
    const n = parseFloat(localStorage.getItem(key) || String(initial));
    return Number.isFinite(n) ? Math.min(max, Math.max(min, n)) : initial;
  });

  const onDragStart = (e: React.MouseEvent) => {
    e.preventDefault();
    const el = ref.current;
    if (!el) return;
    const move = (ev: MouseEvent) => {
      const rect = el.getBoundingClientRect();
      setRatio(Math.min(max, Math.max(min, (ev.clientX - rect.left) / rect.width)));
    };
    const up = () => {
      window.removeEventListener('mousemove', move);
      window.removeEventListener('mouseup', up);
      document.body.style.cursor = '';
      setRatio((r) => { localStorage.setItem(key, String(r)); return r; });
    };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
    document.body.style.cursor = 'col-resize';
  };

  return { ratio, setRatio, ref, onDragStart };
}
