// 共享 UI 原子组件，统一卡片 / 统计 / 说明框 / 徽章 / 术语提示等。
import React from 'react';
import { color, divergeColor } from '../theme';

// ---- Card ----
export const Card: React.FC<{
  title?: React.ReactNode;
  hint?: React.ReactNode;
  right?: React.ReactNode;
  pad?: boolean;
  className?: string;
  style?: React.CSSProperties;
  children: React.ReactNode;
}> = ({ title, hint, right, pad = true, className = '', style, children }) => (
  <div className={`card ${className}`} style={style}>
    <div className={pad ? 'card-pad' : ''}>
      {(title || right) && (
        <div className="card-title" style={{ justifyContent: 'space-between' }}>
          <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {title}
            {hint && <span className="hint">{hint}</span>}
          </span>
          {right}
        </div>
      )}
      {children}
    </div>
  </div>
);

// ---- Stat（标签-值对卡片）----
export const Stat: React.FC<{
  label: React.ReactNode;
  value: React.ReactNode;
  sub?: React.ReactNode;
  tone?: 'default' | 'good' | 'bad' | 'warn' | 'accent';
  mono?: boolean;
}> = ({ label, value, sub, tone = 'default', mono }) => {
  const toneColor: Record<string, string> = {
    default: color.text,
    good: color.good,
    bad: color.bad,
    warn: color.warn,
    accent: color.accent,
  };
  return (
    <div className="card card-pad hoverable">
      <div className="kv-label">{label}</div>
      <div className={`kv-value ${mono ? 'mono' : ''}`} style={{ color: toneColor[tone] }}>
        {value}
      </div>
      {sub != null && <div className="kv-sub">{sub}</div>}
    </div>
  );
};

// ---- 内嵌小统计块（用于卡片内部网格） ----
export const MiniStat: React.FC<{ label: React.ReactNode; value: React.ReactNode; tone?: 'default' | 'good' | 'bad' | 'accent' }> = ({
  label,
  value,
  tone = 'default',
}) => {
  const toneColor: Record<string, string> = { default: color.text, good: color.good, bad: color.bad, accent: color.accent };
  return (
    <div style={{ background: color.surface2, borderRadius: 12, padding: '12px 14px' }}>
      <div style={{ fontSize: 12.5, color: color.textMuted, marginBottom: 4 }}>{label}</div>
      <div className="mono" style={{ fontSize: 19, fontWeight: 600, color: toneColor[tone], letterSpacing: '-0.01em' }}>{value}</div>
    </div>
  );
};

// ---- Callout（视图顶部说明框：做什么 + 怎么读 + caveat）----
// iOS 分组卡片样式；caveat 作为 grouped-footnote text 呈现。
export const Callout: React.FC<{
  what: React.ReactNode;
  read?: React.ReactNode[];
  caveat?: string;
  tone?: 'accent' | 'good';
}> = ({
  what,
  read = [],
  caveat = '设计文档无实测值，以下为真实分钟数据复现结果',
  tone = 'accent',
}) => {
  const accentColor = tone === 'good' ? color.good : color.accent;
  return (
    <div style={{ marginBottom: 24 }}>
      <div
        className="card"
        style={{ padding: '16px 20px', borderLeft: `3px solid ${accentColor}`, borderTopLeftRadius: 16, borderBottomLeftRadius: 16 }}
      >
        <div style={{ fontSize: 15, color: color.text, lineHeight: 1.55, fontWeight: 400, letterSpacing: '-0.01em' }}>
          {what}
        </div>
        {read.length > 0 && (
          <ul style={{ margin: '12px 0 0', paddingLeft: 20, color: color.textMuted, fontSize: 13.5, lineHeight: 1.7 }}>
            {read.map((r, i) => (
              <li key={i} style={{ marginBottom: 2 }}>{r}</li>
            ))}
          </ul>
        )}
      </div>
      {caveat && (
        <div
          style={{
            margin: '8px 4px 0',
            fontSize: 12.5,
            color: color.textFaint,
            display: 'flex',
            alignItems: 'center',
            gap: 5,
            letterSpacing: '-0.005em',
          }}
        >
          <span style={{ color: color.warn }}>⚠</span>
          {caveat}
        </div>
      )}
    </div>
  );
};

// ---- iOS 分段控件 ----
export function Segmented<T extends string>({
  options,
  value,
  onChange,
}: {
  options: { key: T; label: React.ReactNode }[];
  value: T;
  onChange: (v: T) => void;
}) {
  return (
    <div className="segmented" role="group">
      {options.map((o) => (
        <button
          key={o.key}
          className={`seg ${value === o.key ? 'active' : ''}`}
          onClick={() => onChange(o.key)}
          aria-pressed={value === o.key}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

// ---- Badge ----
type BadgeTone = 'good' | 'bad' | 'warn' | 'accent' | 'neutral';
export const Badge: React.FC<{ tone?: BadgeTone; children: React.ReactNode }> = ({
  tone = 'neutral',
  children,
}) => <span className={`badge badge-${tone}`}>{children}</span>;

export const PassBadge: React.FC<{ pass: boolean; trueLabel?: string; falseLabel?: string }> = ({
  pass,
  trueLabel = '通过',
  falseLabel = '未通过',
}) => (
  <Badge tone={pass ? 'good' : 'bad'}>
    {pass ? '✓' : '✕'} {pass ? trueLabel : falseLabel}
  </Badge>
);

// ---- 门控信号小芯片（Discovery 用）----
export const GateChip: React.FC<{ label: string; ok: boolean }> = ({ label, ok }) => (
  <span
    className={`badge ${ok ? 'badge-good' : 'badge-bad'}`}
    style={{ fontSize: 10.5, padding: '1px 7px' }}
  >
    {ok ? '✓' : '✕'} {label}
  </span>
);

// ---- 术语提示（IC / RankIC 等名词解释）----
export const Term: React.FC<{ tip: string; children: React.ReactNode }> = ({ tip, children }) => (
  <span className="term" data-tip={tip}>
    {children}
  </span>
);

// ---- 空状态 / 错误（统一到 StatePanel；保留旧签名作兼容别名，调用点零改动）----
export { EmptyState, ErrorState, LlmUnavailable, StatePanel } from './StatePanel';
import { EmptyState as _EmptyState, ErrorState as _ErrorState } from './StatePanel';

export const Empty: React.FC<{ msg?: string }> = ({ msg = '暂无数据' }) => <_EmptyState title={msg} />;

export const ArtifactError: React.FC<{ msg: string }> = ({ msg }) => (
  <div className="view"><_ErrorState title="产物错误" detail={msg} /></div>
);

// ---- 数值（按正负着色）----
export const Num: React.FC<{ v: number | null | undefined; digits?: number; pct?: boolean; signed?: boolean }> = ({
  v,
  digits = 4,
  pct = false,
  signed = false,
}) => {
  if (v == null || Number.isNaN(v)) return <span className="mono" style={{ color: color.textFaint }}>—</span>;
  const sign = signed && v >= 0 ? '+' : '';
  const txt = pct ? (v * 100).toFixed(pct ? 3 : digits) + '%' : v.toFixed(digits);
  return (
    <span className="mono" style={{ color: divergeColor(v) }}>
      {sign}
      {txt}
    </span>
  );
};

// 视图标题区
export const ViewHeader: React.FC<{ title: string; subtitle?: string }> = ({ title, subtitle }) => (
  <>
    <h1 className="view-title">{title}</h1>
    {subtitle && <div className="view-subtitle">{subtitle}</div>}
  </>
);
