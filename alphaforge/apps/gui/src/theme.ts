// 设计系统令牌（design tokens）——Apple / iOS 语义配色，支持浅色 / 深色 / 自动。
//
// 关键设计：`color.*` 在“读取时”从 :root 上的 CSS 变量解析，因此切换主题后
// 任何引用（包括随每次渲染重建的 ECharts option）都会拿到当前主题的颜色，
// 无需改动各视图中已有的 color.xxx 引用。

// CSS 变量名映射（与 theme.css 中定义一致）
const VAR: Record<string, string> = {
  bg: '--bg',
  surface: '--surface',
  surface2: '--surface-2',
  surfaceHover: '--surface-hover',
  elevated: '--elevated',
  border: '--separator',
  borderStrong: '--separator-strong',
  text: '--label',
  textMuted: '--label-secondary',
  textFaint: '--label-tertiary',
  accent: '--accent',
  accentSoft: '--accent-soft',
  good: '--green',
  goodSoft: '--green-soft',
  bad: '--red',
  badSoft: '--red-soft',
  warn: '--orange',
  warnSoft: '--orange-soft',
  neutral: '--label-secondary',
};

// 深色基线（SSR / 首帧无 CSS 时的回退值，与 theme.css 深色一致）
const FALLBACK: Record<string, string> = {
  bg: '#000000',
  surface: '#1c1c1e',
  surface2: '#2c2c2e',
  surfaceHover: '#3a3a3c',
  elevated: '#2c2c2e',
  border: 'rgba(84,84,88,0.36)',
  borderStrong: 'rgba(84,84,88,0.6)',
  text: '#f5f5f7',
  textMuted: 'rgba(235,235,245,0.6)',
  textFaint: 'rgba(235,235,245,0.3)',
  accent: '#7fa0ce',
  accentSoft: 'rgba(127,160,206,0.18)',
  good: '#3cc4a8',
  goodSoft: 'rgba(60,196,168,0.18)',
  bad: '#f0735e',
  badSoft: 'rgba(240,115,94,0.18)',
  warn: '#ebb45a',
  warnSoft: 'rgba(235,180,90,0.18)',
  neutral: 'rgba(235,235,245,0.6)',
};

function readVar(key: string): string {
  if (typeof document === 'undefined') return FALLBACK[key];
  const v = getComputedStyle(document.documentElement).getPropertyValue(VAR[key]).trim();
  return v || FALLBACK[key];
}

type ColorKey = keyof typeof FALLBACK;
type Palette = Record<ColorKey, string>;

// 读取时解析的代理：color.accent 等价于当前主题下的 CSS 变量值
export const color: Palette = new Proxy({} as Palette, {
  get: (_t, prop: string) => readVar(prop),
}) as Palette;

export const space = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32 } as const;
export const radius = { sm: 8, md: 12, lg: 16, xl: 20, pill: 999 } as const;

export const font = {
  // Apple system stack（含 PingFang SC，保证中文 UI 字形）
  sans:
    '-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "PingFang SC", "Hiragino Sans GB", system-ui, sans-serif',
  mono: '"SF Mono", ui-monospace, Menlo, Monaco, "Cascadia Code", monospace',
  display: 28,
  h1: 22,
  h2: 17,
  h3: 15,
  body: 13,
  small: 12,
  tiny: 11,
} as const;

export const shadow = {
  card: '0 1px 3px rgba(0,0,0,0.06), 0 0 0 0.5px rgba(0,0,0,0.04)',
  raised: '0 8px 30px rgba(0,0,0,0.12)',
} as const;

export function divergeColor(v: number | null | undefined): string {
  if (v == null) return color.textFaint;
  return v >= 0 ? color.good : color.bad;
}

// 顺序色阶（热力图 0..1）——ColorBrewer Blues（Nature 常用），与主题无关
export const SEQUENTIAL_SCALE = ['#eff3ff', '#c6dbef', '#9ecae1', '#6baed6', '#3182bd', '#08519c'];

// 发散色阶（IC / 收益 +/-）——NPG 珊瑚红 → 中性灰 → NPG 青绿（负 → 正）
export function divergingScale(): string[] {
  return [color.bad, '#f3a18f', color.surface2, '#91d1c2', color.good];
}
export const DIVERGING_SCALE = ['#e64b35', '#f3a18f', '#cfcfcf', '#91d1c2', '#00a087'];

export function fmt(v: number | null | undefined, digits = 4): string {
  if (v == null || Number.isNaN(v)) return '—';
  return v.toFixed(digits);
}
export function fmtPct(v: number | null | undefined, digits = 3): string {
  if (v == null || Number.isNaN(v)) return '—';
  return (v * 100).toFixed(digits) + '%';
}
export function fmtSigned(v: number | null | undefined, digits = 4): string {
  if (v == null || Number.isNaN(v)) return '—';
  return (v >= 0 ? '+' : '') + v.toFixed(digits);
}

// 模型 id -> 简洁展示名（隐藏 vendor 细节，如 claude-sonnet-4-6 -> Sonnet 4.6）
const _MODEL_SHORT: Record<string, string> = {
  'claude-opus-4-8': 'Opus 4.8', 'claude-opus-4-7': 'Opus 4.7', 'claude-opus-4-6': 'Opus 4.6',
  'claude-opus-4-5': 'Opus 4.5', 'claude-sonnet-4-6': 'Sonnet 4.6', 'claude-haiku-4-5': 'Haiku 4.5',
};
export function modelShort(id?: string | null): string {
  if (!id) return '';
  return _MODEL_SHORT[id] || id.replace(/^claude-/, '').replace(/-/g, ' ');
}
// provider/model -> 面向用户的来源标签：不暴露 "claude_cli" 等内部名，统一为 "LLM·模型" / "离线确定性"
export function llmLabel(provider?: string | null, model?: string | null): string {
  if (!provider || provider === 'offline') return '离线确定性';
  const m = modelShort(model || '');
  return m ? `LLM · ${m}` : 'LLM';
}

// ---- 主题控制 ----
export type ThemeMode = 'light' | 'dark' | 'auto';
const THEME_KEY = 'mfa-theme';

export function getStoredTheme(): ThemeMode {
  if (typeof localStorage === 'undefined') return 'auto';
  const v = localStorage.getItem(THEME_KEY);
  return v === 'light' || v === 'dark' || v === 'auto' ? v : 'auto';
}

export function applyTheme(mode: ThemeMode): void {
  if (typeof document === 'undefined') return;
  const sysDark =
    typeof matchMedia !== 'undefined' && matchMedia('(prefers-color-scheme: dark)').matches;
  const effective = mode === 'auto' ? (sysDark ? 'dark' : 'light') : mode;
  document.documentElement.setAttribute('data-theme', effective);
  document.documentElement.style.colorScheme = effective;
  try {
    localStorage.setItem(THEME_KEY, mode);
  } catch {
    /* ignore */
  }
}
