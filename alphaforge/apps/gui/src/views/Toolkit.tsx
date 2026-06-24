// 统一底座（B-1）：研究 Agent / Agent Swarm / 全链路流水线 三入口共享的研究工具层与口径快照。
import React, { useEffect, useState } from 'react';
import { getToolkit } from '../api';
import type { ToolkitInfo } from '../types';
import LoadingSpinner from '../components/LoadingSpinner';
import { Callout, Card, Empty, ViewHeader } from '../components/ui';
import { color } from '../theme';

const CAT_COLOR: Record<string, string> = {
  因子: color.accent, 评估: color.accent, 回测: color.good, 统计: color.good,
  样本外: color.warn, 协议: color.warn, 对抗: color.bad, 成本: color.textMuted, LLM: color.accent,
};

const CALIBER_LABEL: Record<string, string> = {
  standardization: '横截面标准化', ic_method: 'IC 方法', neutralize: '中性化', neutralize_style: '风格代理',
  sealed_protocol: '封闭协议', governance: '治理门控', llm_mode: '双轨 LLM 模式', cost: '成本模型', entries: '入口',
};

const Toolkit: React.FC = () => {
  const [data, setData] = useState<ToolkitInfo | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getToolkit().then((d) => { setData(d); setLoading(false); });
  }, []);

  if (loading) return <div className="view"><LoadingSpinner /></div>;
  if (!data) return <div className="view"><ViewHeader title="统一底座" /><Empty msg="工具层信息不可用" /></div>;

  const cal = data.caliber ?? {};
  const cache = data.llm_cache;

  const renderVal = (k: string, v: unknown): React.ReactNode => {
    if (k === 'cost' && v && typeof v === 'object') {
      const c = v as Record<string, number>;
      return <span className="mono">{c.roundtrip_bps} bp 往返（佣金 {c.commission_bps} · 印花 {c.stamp_bps} · 滑点 {c.slippage_bps}）</span>;
    }
    if (Array.isArray(v)) return <span>{v.join(' · ')}</span>;
    if (typeof v === 'boolean') return <span style={{ color: v ? color.good : color.textMuted }}>{v ? '开启' : '关闭'}</span>;
    return <span className="mono">{String(v)}</span>;
  };

  return (
    <div className="view">
      <ViewHeader title="统一底座" subtitle="三入口共享同一研究内核与评估口径（B-1：打通底层，保留两入口）" />

      <Callout
        what={<>研究 Agent（单票日内）/ Agent Swarm（并行）/ 全链路流水线三个入口，调用同一套研究工具与口径。
          因子标准化、横截面 RankIC、净收益与成本、封闭协议、对抗 critic、双轨 LLM 都来自统一工具层，
          从源头杜绝口径漂移。</>}
        read={[
          <>下方「统一口径快照」是当前三入口共享的评估底座；任一入口的结果都按此口径计算。</>,
          <>「共享工具」表列出每个工具及其使用方；右侧「双轨 LLM」显示当前模式与缓存命中。</>,
        ]}
      />

      <div className="grid grid-2" style={{ marginBottom: 20 }}>
        <Card pad title="统一口径快照">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {Object.entries(cal).map(([k, v]) => (
              <div key={k} style={{ display: 'flex', gap: 10, fontSize: 12.5, lineHeight: 1.5 }}>
                <span style={{ flex: '0 0 92px', color: color.textMuted }}>{CALIBER_LABEL[k] ?? k}</span>
                <span style={{ color: color.text }}>{renderVal(k, v)}</span>
              </div>
            ))}
          </div>
        </Card>
        <Card pad title="双轨 LLM（B-3）" hint={`模式 ${cache?.mode ?? '—'}`}>
          <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 12, lineHeight: 1.6 }}>
            explore 实跑并写缓存 · replay 只读缓存（确定可复现、不发起实时调用）· auto 命中即取否则实跑。
            缓存键 = hash(provider+model+system+prompt)。
          </div>
          <div className="grid grid-4" style={{ gap: 8 }}>
            {[['命中', cache?.hit], ['未命中', cache?.miss], ['实跑', cache?.live], ['写入', cache?.write]].map(([l, n]) => (
              <div key={l as string} style={{ background: color.surface2, borderRadius: 10, padding: '10px 8px', textAlign: 'center' }}>
                <div className="mono" style={{ fontSize: 20, fontWeight: 600, color: color.accent }}>{(n as number) ?? 0}</div>
                <div style={{ fontSize: 11, color: color.textMuted }}>{l as string}</div>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <Card title="共享工具" hint={`${data.tools.length} 个 · 三入口共用`} pad={false}>
        <table className="tbl">
          <thead><tr><th>工具</th><th>类别</th><th>说明</th><th>使用方</th></tr></thead>
          <tbody>
            {data.tools.map((t) => (
              <tr key={t.name}>
                <td className="mono" style={{ color: color.accent, whiteSpace: 'nowrap' }}>{t.name}</td>
                <td><span style={{ fontSize: 11, fontWeight: 600, color: CAT_COLOR[t.category] ?? color.textMuted }}>{t.category}</span></td>
                <td style={{ color: color.textMuted, fontSize: 12.5, lineHeight: 1.5 }}>{t.summary}</td>
                <td>
                  <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                    {t.used_by.map((u) => (
                      <span key={u} style={{ fontSize: 10.5, color: color.textFaint, background: color.surface2, borderRadius: 6, padding: '2px 6px', whiteSpace: 'nowrap' }}>{u}</span>
                    ))}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
};

export default Toolkit;
