// 解释助手（用户友好）：右下角浮动按钮 → 抽屉式对话，随时问"这是什么意思 / 这一步在做什么"。
// 携带当前页面上下文给后端 /api/explain（LLM + 离线术语表兜底）。
import React, { useEffect, useRef, useState } from 'react';
import { explain } from '../api';
import { color } from '../theme';

type Msg = { role: 'user' | 'bot'; text: string; source?: string };

const QUICK = ['IC 是什么', 'Newey-West', 'DSR', 'GRPO 组合搜索', 'Pareto 前沿', '净收益与成本', '涨停禁买'];
// 结合当前运行产物的上下文化追问
const QUICK_CTX = ['这个组合为什么显著', '当前这步在做什么', '这些数字代表什么'];

const HelpAssistant: React.FC<{ context: string; runId?: string; view?: string }> = ({ context, runId, view }) => {
  const [open, setOpen] = useState(false);
  const [msgs, setMsgs] = useState<Msg[]>([
    { role: 'bot', text: '我是这个系统的助教。可以问我任何名词（IC、Newey-West、DSR、GRPO、Pareto、净收益…）或某一步在做什么。' },
  ]);
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState(false);
  const bodyRef = useRef<HTMLDivElement>(null);

  useEffect(() => { bodyRef.current?.scrollTo({ top: bodyRef.current.scrollHeight, behavior: 'smooth' }); }, [msgs, open]);

  const ask = async (text: string) => {
    const t = text.trim();
    if (!t || busy) return;
    setMsgs((m) => [...m, { role: 'user', text: t }]);
    setQ('');
    setBusy(true);
    const res = await explain(t, context, { runId, view });
    setMsgs((m) => [...m, { role: 'bot', text: res?.answer || '抱歉，暂时无法解释，请稍后再试。', source: res?.source }]);
    setBusy(false);
  };
  const quick = runId ? [...QUICK_CTX, ...QUICK] : QUICK;

  return (
    <>
      <button className="help-fab" onClick={() => setOpen((o) => !o)} title="解释助手" aria-label="help assistant">
        {open ? '✕' : '?'}
      </button>
      {open && (
        <div className="help-drawer material">
          <div className="help-head">
            <span style={{ fontWeight: 600, fontSize: 14 }}>解释助手</span>
            <span style={{ fontSize: 11.5, color: color.textFaint }}>
              {runId ? `结合当前运行作答 · ${context}` : (context || '随时提问')}
            </span>
          </div>
          <div className="help-body" ref={bodyRef}>
            {msgs.map((m, i) => (
              <div key={i} className={`help-msg ${m.role}`}>
                {m.text}
                {m.source === 'glossary' && <span className="help-src">术语表</span>}
                {m.source === 'llm' && <span className="help-src">AI</span>}
              </div>
            ))}
            {busy && <div className="help-msg bot"><span className="working-dot" style={{ display: 'inline-block' }} /> 思考中…</div>}
          </div>
          <div className="help-quick">
            {quick.map((k) => (
              <button key={k} className="help-chip" onClick={() => ask(k)} disabled={busy}>{k}</button>
            ))}
          </div>
          <div className="help-input">
            <input
              className="input" value={q} onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') ask(q); }}
              placeholder="问点什么…（如：这一步在做什么）" style={{ flex: 1 }}
            />
            <button className="btn-ghost" onClick={() => ask(q)} disabled={busy || !q.trim()}>发送</button>
          </div>
        </div>
      )}
    </>
  );
};

export default HelpAssistant;
