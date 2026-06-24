import React from 'react';
import { color } from '../theme';

const LoadingSpinner: React.FC<{ label?: string; compact?: boolean }> = ({ label = '加载中…', compact }) => (
  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', padding: compact ? 24 : 48, color: color.textMuted, gap: 10 }}>
    <div
      style={{
        width: 18,
        height: 18,
        border: `2px solid ${color.border}`,
        borderTop: `2px solid ${color.accent}`,
        borderRadius: '50%',
        animation: 'spin 0.8s linear infinite',
      }}
    />
    <span style={{ fontSize: 13 }}>{label}</span>
  </div>
);

export default LoadingSpinner;
