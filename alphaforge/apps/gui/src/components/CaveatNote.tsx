import React from 'react';
import { color } from '../theme';

interface CaveatNoteProps {
  text?: string;
}

// 兼容旧用法的独立 caveat 组件；新视图请优先使用 ui.tsx 中的 Callout（自带 caveat）。
const CaveatNote: React.FC<CaveatNoteProps> = ({
  text = '设计文档无实测值，以下为真实分钟数据复现结果',
}) => (
  <div
    style={{
      background: color.warnSoft,
      border: `1px solid ${color.border}`,
      borderLeft: `3px solid ${color.warn}`,
      borderRadius: 8,
      padding: '8px 14px',
      fontSize: 11.5,
      color: color.warn,
      marginBottom: 12,
    }}
  >
    ⚠ {text}
  </div>
);

export default CaveatNote;
