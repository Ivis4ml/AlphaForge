// 对抗 critic 卡片（B-2）：展示红队反驳结论、稳健度与逐条反驳。机械判定为准、LLM 红队附加。
import React from 'react';
import type { Critique } from '../types';
import { Card } from './ui';
import { color } from '../theme';

const SEV_COLOR: Record<string, string> = { high: color.bad, medium: color.warn, low: color.textFaint };
const SEV_LABEL: Record<string, string> = { high: '严重', medium: '关注', low: '轻微' };

const CritiqueCard: React.FC<{ critique: Critique; title?: string; compact?: boolean }> = ({ critique, title = '对抗 critic', compact }) => {
  if (!critique) return null;
  const survives = critique.survives;
  const accent = survives ? color.good : color.bad;
  const objs = critique.objections ?? [];
  return (
    <Card pad title={title} hint={`稳健度 ${critique.score ?? '—'}`}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: objs.length ? 10 : 0 }}>
        <span style={{
          fontSize: 12, fontWeight: 700, color: '#fff', background: accent,
          borderRadius: 999, padding: '3px 12px',
        }}>{survives ? '存活' : '被否决'}</span>
        <span style={{ fontSize: 12.5, color: color.textMuted, lineHeight: 1.5 }}>{critique.verdict}</span>
      </div>
      {!compact && objs.length > 0 && (
        <ul style={{ margin: '4px 0 0', padding: 0, listStyle: 'none', display: 'flex', flexDirection: 'column', gap: 6 }}>
          {objs.map((o, i) => (
            <li key={i} style={{ display: 'flex', gap: 8, alignItems: 'baseline', fontSize: 12 }}>
              <span style={{ flex: '0 0 auto', fontSize: 10.5, fontWeight: 600, color: SEV_COLOR[o.severity], minWidth: 30 }}>
                {SEV_LABEL[o.severity] ?? o.severity}
              </span>
              <span className="mono" style={{ flex: '0 0 auto', color: color.textFaint, minWidth: 110 }}>{o.check}</span>
              <span style={{ color: color.textMuted, lineHeight: 1.5 }}>{o.detail}</span>
            </li>
          ))}
        </ul>
      )}
      {critique.llm && (
        <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 10, lineHeight: 1.6 }}>
          LLM 红队（附加，不翻转机械判定）：{critique.llm.refuted ? '主张可反驳' : '未能反驳'} · {critique.llm.reason}
        </div>
      )}
    </Card>
  );
};

export default CritiqueCard;
