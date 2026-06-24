// 共享 ECharts 主题与坐标轴 / 提示框基线配置（Apple 风格，浅 / 深色自适应）。
//
// 颜色在“读取时”从 theme.ts 的 color 代理（CSS 变量）解析；tooltipStyle / legendStyle
// 用 Proxy 暴露，使 `...tooltipStyle` 在每次渲染展开时拿到当前主题的实时值。
import { color, font, SEQUENTIAL_SCALE, DIVERGING_SCALE } from './theme';

const axisLabel = () => ({ color: color.textMuted, fontSize: 11, fontFamily: font.sans });
const splitLine = () => ({ lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } });
const axisLine = () => ({ lineStyle: { color: color.border } });

// 实时解析的样式对象（支持对象展开）
function liveObject<T extends Record<string, unknown>>(producer: () => T): T {
  return new Proxy({} as T, {
    get: (_t, p: string) => producer()[p as keyof T],
    ownKeys: () => Reflect.ownKeys(producer()),
    has: (_t, p) => p in producer(),
    getOwnPropertyDescriptor: (_t, p) => ({
      enumerable: true,
      configurable: true,
      value: producer()[p as keyof T],
    }),
  });
}

export const tooltipStyle = liveObject(() => ({
  backgroundColor: color.elevated,
  borderColor: color.border,
  borderWidth: 0.5,
  padding: [8, 12],
  textStyle: { color: color.text, fontSize: 12.5, fontFamily: font.sans },
  extraCssText: 'border-radius:12px;box-shadow:0 8px 30px rgba(0,0,0,0.18);backdrop-filter:blur(20px);',
}));

export const legendStyle = liveObject(() => ({
  textStyle: { color: color.textMuted, fontSize: 12, fontFamily: font.sans },
  inactiveColor: color.textFaint,
  icon: 'roundRect',
  itemWidth: 12,
  itemHeight: 8,
  itemGap: 16,
}));

export function categoryAxis(data: (string | number)[], rotate = 0) {
  return {
    type: 'category' as const,
    data,
    axisLabel: { ...axisLabel(), rotate },
    axisLine: axisLine(),
    axisTick: { show: false },
  };
}

export function valueAxis(name?: string) {
  return {
    type: 'value' as const,
    name,
    nameTextStyle: { color: color.textFaint, fontSize: 11, fontFamily: font.sans },
    axisLabel: axisLabel(),
    axisLine: { show: false },
    splitLine: splitLine(),
  };
}

export const baseGrid = { top: 36, bottom: 44, left: 56, right: 24, containLabel: true };

export function baseOption(overrides: Record<string, unknown> = {}) {
  return {
    backgroundColor: 'transparent',
    textStyle: { fontFamily: font.sans },
    tooltip: { trigger: 'axis' as const, ...tooltipStyle },
    grid: baseGrid,
    ...overrides,
  };
}

export const SEQ = SEQUENTIAL_SCALE;
export const DIV = DIVERGING_SCALE;

export function divergingBar(values: (number | null)[]) {
  return values.map((v) => ({
    value: v,
    itemStyle: { color: (v ?? 0) >= 0 ? color.good : color.bad, borderRadius: [5, 5, 0, 0] },
  }));
}

export function divergingBarH(values: (number | null)[]) {
  return values.map((v) => ({
    value: v,
    itemStyle: { color: (v ?? 0) >= 0 ? color.good : color.bad, borderRadius: [0, 5, 5, 0] },
  }));
}

// 按类别数量计算横向条形图的容器高度（每条约 34px + 上下边距）
export function barChartHeight(count: number, perBar = 34, pad = 56): number {
  return Math.max(160, count * perBar + pad);
}

// 相关性热力图（|corr| 用顺序蓝阶；展示数值）
export function correlationHeatmapOption(ids: string[], matrix: (number | null)[][]) {
  const cells: [number, number, number | null][] = [];
  matrix.forEach((row, ri) => {
    row.forEach((v, ci) => {
      cells.push([ci, ri, v == null ? null : Math.abs(v)]);
    });
  });
  const shortId = (s: string) => (s.length > 12 ? s.slice(0, 11) + '…' : s);
  return {
    backgroundColor: 'transparent',
    textStyle: { fontFamily: font.sans },
    tooltip: {
      ...tooltipStyle,
      formatter: (p: { value: [number, number, number | null] }) =>
        `${ids[p.value[1]] ?? ''} × ${ids[p.value[0]] ?? ''}<br/>|相关|：${p.value[2] == null ? '—' : p.value[2].toFixed(3)}`,
    },
    grid: { top: 8, bottom: 96, left: 110, right: 24, containLabel: true },
    xAxis: {
      type: 'category' as const,
      data: ids,
      axisLabel: { color: color.textMuted, fontSize: 10, rotate: 45, interval: 0, fontFamily: font.mono, formatter: shortId },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
      splitArea: { show: true },
    },
    yAxis: {
      type: 'category' as const,
      data: ids,
      axisLabel: { color: color.textMuted, fontSize: 10, interval: 0, fontFamily: font.mono, formatter: shortId },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
      splitArea: { show: true },
    },
    visualMap: {
      min: 0, max: 1, calculable: true,
      inRange: { color: SEQUENTIAL_SCALE },
      textStyle: { color: color.textMuted, fontSize: 10 },
      orient: 'horizontal' as const, left: 'center', bottom: 8, itemWidth: 12, itemHeight: 90,
    },
    series: [{
      type: 'heatmap' as const,
      data: cells,
      itemStyle: { borderColor: color.surface, borderWidth: 1 },
      label: {
        show: ids.length <= 12,
        fontSize: 9,
        color: color.text,
        formatter: (p: { value: [number, number, number | null] }) => (p.value[2] == null ? '' : p.value[2].toFixed(2)),
      },
      emphasis: { itemStyle: { shadowBlur: 6, shadowColor: 'rgba(0,0,0,0.4)' } },
    }],
  };
}

// y 轴长标签省略（保留前后字符），完整内容由 tooltip 给出
function ellipsizeLabel(s: string, max = 18): string {
  if (s.length <= max) return s;
  return s.slice(0, max - 1) + '…';
}

interface HBarItem {
  name: string;      // 类别（因子 / 候选 id）
  value: number | null;
  full?: string;     // tooltip 完整文本（id + 公式等）
}

/**
 * 通用横向条形图：类别在 y 轴、数值在 x 轴。
 * - 自动按正负发散着色
 * - y 标签省略 + tooltip 显示完整内容
 * - 每条末端标注数值
 * 调用方应据 items.length 用 barChartHeight() 设置容器高度。
 */
export function horizontalBarOption(opts: {
  items: HBarItem[];
  xName?: string;
  pct?: boolean;          // 数值是否按百分比展示
  digits?: number;
  labelMax?: number;      // y 标签最大字符数
  leftMargin?: number;
}) {
  const { items, xName, pct = false, digits = 4, labelMax = 18, leftMargin = 150 } = opts;
  // ECharts y 轴自下而上，反转使第一项显示在顶部
  const rev = [...items].reverse();
  const fmtVal = (v: number | null) =>
    v == null ? '—' : pct ? (v * 100).toFixed(2) + '%' : (v >= 0 ? '' : '') + v.toFixed(digits);
  return baseOption({
    tooltip: {
      trigger: 'axis' as const,
      axisPointer: { type: 'shadow' as const },
      ...tooltipStyle,
      formatter: (ps: { dataIndex: number }[]) => {
        const it = rev[ps[0]?.dataIndex ?? 0];
        const head = it?.full ? `<b>${it.name}</b><br/><span style="font-family:${font.mono};font-size:11px">${it.full}</span>` : `<b>${it?.name}</b>`;
        return `${head}<br/>${xName ?? '值'}：${fmtVal(it?.value ?? null)}`;
      },
    },
    grid: { top: 16, bottom: 36, left: leftMargin, right: 56, containLabel: true },
    xAxis: valueAxis(xName),
    yAxis: {
      type: 'category' as const,
      data: rev.map((d) => d.name),
      axisLabel: {
        ...{ color: color.textMuted, fontSize: 11.5, fontFamily: font.mono },
        formatter: (s: string) => ellipsizeLabel(s, labelMax),
        interval: 0,
      },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
    },
    series: [
      {
        type: 'bar' as const,
        barMaxWidth: 22,
        data: rev.map((d) => ({
          value: d.value,
          itemStyle: { color: (d.value ?? 0) >= 0 ? color.good : color.bad, borderRadius: [0, 5, 5, 0] },
        })),
        label: {
          show: true,
          position: 'right' as const,
          color: color.textMuted,
          fontSize: 11,
          fontFamily: font.mono,
          formatter: (p: { value: number | null }) => fmtVal(p.value),
        },
      },
    ],
  });
}
