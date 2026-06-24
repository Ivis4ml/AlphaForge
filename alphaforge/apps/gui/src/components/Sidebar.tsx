import React from 'react';
import { NavLink } from 'react-router-dom';
import { color } from '../theme';

// macOS 源列表风格：单线字形 + 选中行 tinted 圆角高亮
const WORKBENCH = [
  { to: '/', label: '研究 Agent', fallback: '◉', highlight: true },
  { to: '/pipeline', label: '全链路流水线', fallback: '⟳', highlight: true },
];
const REFERENCE = [
  { to: '/toolkit', label: '统一底座', fallback: '⊞' },
  { to: '/runs', label: '运行管理', fallback: '▦' },
];
const DEEP = [
  { to: '/data-quality', label: '数据质量', fallback: '≋' },
  { to: '/factors', label: '因子库', fallback: '▤' },
  { to: '/backtest', label: '回测', fallback: '◷' },
  { to: '/experiments', label: '四实验', fallback: '⚗' },
  { to: '/ablation', label: '消融对比', fallback: '⇄' },
  { to: '/discovery', label: '因子发现', fallback: '✦' },
  { to: '/factor-combo', label: '组合构建', fallback: '◈' },
  { to: '/agent', label: '搜寻 Agent', fallback: '◎' },
  { to: '/governance', label: '治理', fallback: '⛨' },
];

type NavItem = { to: string; label: string; fallback: string; highlight?: boolean };

function renderItem({ to, label, fallback, highlight }: NavItem) {
  return (
    <NavLink
      key={to}
      to={to}
      end={to === '/'}
      style={({ isActive }) => ({
        display: 'flex',
        alignItems: 'center',
        gap: 11,
        padding: '6px 10px',
        minHeight: 30,
        color: isActive ? '#fff' : color.text,
        background: isActive ? color.accent : 'transparent',
        fontSize: 14,
        fontWeight: 500,
        borderRadius: 8,
        letterSpacing: '-0.01em',
        transition: 'background 0.18s ease, color 0.18s ease',
      })}
    >
      {({ isActive }: { isActive: boolean }) => (
        <>
          <span style={{ fontSize: 14, width: 18, textAlign: 'center', color: isActive ? '#fff' : highlight ? color.accent : color.textMuted }}>
            {fallback}
          </span>
          {label}
        </>
      )}
    </NavLink>
  );
}

const Sidebar: React.FC = () => (
  <nav
    className="material"
    style={{
      width: 224,
      borderRight: `0.5px solid ${color.border}`,
      display: 'flex',
      flexDirection: 'column',
      padding: '16px 12px',
      flexShrink: 0,
      position: 'sticky',
      top: 0,
      height: '100vh',
    }}
  >
    <div style={{ padding: '4px 10px 16px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
        <div
          style={{
            width: 30, height: 30, borderRadius: 8,
            background: color.accent,
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            fontSize: 17, fontWeight: 600, color: '#fff',
          }}
        >
          λ
        </div>
        <div>
          <div style={{ fontSize: 15, fontWeight: 600, letterSpacing: '-0.01em', color: color.text, lineHeight: 1.2 }}>
            AlphaForge
          </div>
          <div style={{ fontSize: 12, color: color.textFaint }}>Trading Codex Plus · 美股因子研究</div>
        </div>
      </div>
    </div>

    <div className="group-header" style={{ paddingLeft: 10, paddingBottom: 5 }}>工作台</div>
    <div style={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      {WORKBENCH.map((item) => renderItem(item))}
    </div>

    <div className="group-header" style={{ marginTop: 14, paddingLeft: 10, paddingBottom: 5 }}>参考</div>
    <div style={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      {REFERENCE.map((item) => renderItem(item))}
    </div>

    <div className="group-header" style={{ marginTop: 14, paddingLeft: 10, paddingBottom: 5 }}>深入分析</div>
    <div style={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      {DEEP.map((item) => renderItem(item))}
    </div>

    <div style={{ marginTop: 'auto', padding: '12px 10px 4px', fontSize: 11.5, color: color.textFaint, lineHeight: 1.5 }}>
      美股分钟线因子策略搜寻
    </div>
  </nav>
);

export default Sidebar;
