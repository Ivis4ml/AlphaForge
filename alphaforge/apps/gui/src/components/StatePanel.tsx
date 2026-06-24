// 统一的状态展示组件族（空 / 错误 / 警示），替代散乱的 Empty/ArtifactError/裸文案，统一视觉与留白。
import React from 'react';

type Variant = 'empty' | 'error' | 'warn';
const ICON: Record<Variant, string> = { empty: '◳', error: '✕', warn: '⚠' };

export const StatePanel: React.FC<{
  variant?: Variant;
  title: string;
  detail?: React.ReactNode;
  action?: React.ReactNode;
}> = ({ variant = 'empty', title, detail, action }) => (
  <div className={`state-panel ${variant}`}>
    <span className="state-icon">{ICON[variant]}</span>
    <div className="state-title">{title}</div>
    {detail && <div className="state-detail">{detail}</div>}
    {action && <div className="state-action">{action}</div>}
  </div>
);

export const EmptyState: React.FC<{ title?: string; detail?: React.ReactNode; action?: React.ReactNode }> = ({
  title = '暂无数据', detail, action,
}) => <StatePanel variant="empty" title={title} detail={detail} action={action} />;

export const ErrorState: React.FC<{ title?: string; detail?: React.ReactNode; onRetry?: () => void }> = ({
  title = '出错了', detail, onRetry,
}) => (
  <StatePanel variant="error" title={title} detail={detail}
    action={onRetry ? <button className="btn-ghost" onClick={onRetry}>重试</button> : undefined} />
);

export const LlmUnavailable: React.FC<{ detail?: React.ReactNode }> = ({ detail }) => (
  <StatePanel variant="warn" title="LLM 不可用（已用离线兜底）" detail={detail} />
);
