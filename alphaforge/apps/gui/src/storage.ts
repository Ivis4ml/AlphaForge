// localStorage 安全读写：不可用（隐私模式 / SSR）时回退默认值，永不抛。
export function readStorage(key: string, fallback = ''): string {
  try {
    const v = window.localStorage.getItem(key);
    return v == null ? fallback : v;
  } catch {
    return fallback;
  }
}

export function writeStorage(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // 忽略：存储不可用不影响功能
  }
}

export function readNumberStorage(key: string, fallback: number, min?: number, max?: number): number {
  const raw = readStorage(key, '');
  const n = Number(raw);
  if (raw === '' || !Number.isFinite(n)) return fallback;
  if (min != null && n < min) return min;
  if (max != null && n > max) return max;
  return n;
}
