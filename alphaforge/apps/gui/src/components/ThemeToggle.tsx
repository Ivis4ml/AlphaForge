import React from 'react';
import { useTheme } from '../ThemeContext';
import type { ThemeMode } from '../theme';

const OPTIONS: { key: ThemeMode; label: string; glyph: string }[] = [
  { key: 'light', label: '浅色', glyph: '☀' },
  { key: 'dark', label: '深色', glyph: '☾' },
  { key: 'auto', label: '自动', glyph: '◐' },
];

const ThemeToggle: React.FC = () => {
  const { mode, setMode } = useTheme();
  return (
    <div className="segmented" role="group" aria-label="外观模式">
      {OPTIONS.map((o) => (
        <button
          key={o.key}
          className={`seg ${mode === o.key ? 'active' : ''}`}
          onClick={() => setMode(o.key)}
          title={o.label}
          aria-pressed={mode === o.key}
        >
          <span style={{ marginRight: 5, fontSize: 12 }}>{o.glyph}</span>
          {o.label}
        </button>
      ))}
    </div>
  );
};

export default ThemeToggle;
