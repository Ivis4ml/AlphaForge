// 全局状态条（布局优化）：把「当前运行 / 口径 / 行情粒度 / LLM 模式」从各视图内部收敛到固定位置。
import React, { useEffect, useState } from 'react';
import RunSelector from './RunSelector';
import { getConfig, getToolkit, getAdvisorReview } from '../api';
import type { ApiConfig, AdvisorVerdict } from '../types';

const VERDICT_LABEL: Record<AdvisorVerdict, string> = { pass: '通过', watch: '观察', fail: '阻断' };

const StatusBar: React.FC<{ runId: string; onSelect: (id: string) => void; hideRun?: boolean }> = ({ runId, onSelect, hideRun }) => {
  const [cfg, setCfg] = useState<ApiConfig | null>(null);
  const [llmMode, setLlmMode] = useState<string>('');
  const [audit, setAudit] = useState<{ verdict: AdvisorVerdict; score: number } | null>(null);

  useEffect(() => {
    getConfig().then(setCfg);
    getToolkit().then((t) => setLlmMode(t?.caliber?.llm_mode as string || t?.llm_cache?.mode || ''));
  }, []);

  useEffect(() => {
    let alive = true;
    setAudit(null);
    if (!runId) return;
    getAdvisorReview(runId).then((d) => {
      if (alive && d && !d.error && d.overall) setAudit({ verdict: d.overall.verdict, score: d.overall.score });
    });
    return () => { alive = false; };
  }, [runId]);

  return (
    <div className="status-bar material">
      {!hideRun && (
        <>
          <span className="sb-seg"><span className="sb-k">运行</span><RunSelector selectedRunId={runId} onSelect={onSelect} /></span>
          <span className="sb-sep" />
        </>
      )}
      <span className="sb-seg"><span className="sb-k">口径</span><span className="sb-v mono">{cfg?.caliber_version ?? '—'}</span></span>
      <span className="sb-seg"><span className="sb-k">粒度</span><span className="sb-v mono">{cfg?.resolution ?? '—'}</span></span>
      {audit && (
        <>
          <span className="sb-sep" />
          <span className="sb-seg"><span className="sb-k">审计</span>
            <span className={`sb-audit ${audit.verdict}`} title={`Advisor 交叉评审：${VERDICT_LABEL[audit.verdict]} · ${audit.score}/100`}>
              {VERDICT_LABEL[audit.verdict]} {audit.score}
            </span>
          </span>
        </>
      )}
      <span className="sb-sep" />
      <span className="sb-seg">
        <span className="sb-dot" />
        <span className="sb-k">LLM</span>
        <span className="sb-v">{llmMode || 'auto'}{cfg?.react_default_model ? ` · ${cfg.react_default_model.replace('claude-', '')}` : ''}</span>
      </span>
    </div>
  );
};

export default StatusBar;
