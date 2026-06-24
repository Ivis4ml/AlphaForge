import React, { useEffect, useState } from 'react';
import { getDataQuality } from '../api';
import type { DataQuality } from '../types';
import LoadingSpinner from '../components/LoadingSpinner';
import { Callout, Stat, Card, Badge, PassBadge, Empty, ArtifactError, ViewHeader } from '../components/ui';
import { color } from '../theme';

interface Props { runId: string }

const DataQualityView: React.FC<Props> = ({ runId }) => {
  const [data, setData] = useState<DataQuality | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getDataQuality(runId).then((d) => { setData(d); setLoading(false); });
  }, [runId]);

  if (loading) return <div className="view"><LoadingSpinner /></div>;
  if (!data) return <div className="view"><ViewHeader title="数据质量" /><Empty /></div>;
  const anyData = data as unknown as Record<string, unknown>;
  if ('error' in anyData) return <ArtifactError msg={anyData.error as string} />;

  return (
    <div className="view">
      <ViewHeader title="数据质量" subtitle="分钟 Bar 数据的多项完整性与异常检查" />

      <Callout
        what={
          <>
            数据质量模块对分钟 Bar 做多项检查：零成交、复权缺失、封板、价格异常等。
            网格 bar 数（每日 <strong>{data.grid_size}</strong> 根）决定因子回看窗口的实际时间跨度。
          </>
        }
        read={[
          <>检查清单中绿色徽章表示<strong style={{ color: color.good }}>通过</strong>，黄色为<strong style={{ color: color.warn }}>软性告警</strong>，需人工核查。</>,
          <>“实测值”超出“阈值”即标记告警；右列备注给出该检查的含义。</>,
          <>底部列出缺失分钟日，用于判断回测区间是否存在数据空洞。</>,
        ]}
      />

      <div className="grid grid-4" style={{ marginBottom: 24 }}>
        <Stat label="总行数" value={data.n_rows?.toLocaleString() ?? '—'} mono />
        <Stat label="标的数" value={data.n_symbols ?? '—'} mono />
        <Stat label="交易日数" value={data.n_days ?? '—'} mono />
        <Stat label="网格 Bar 数 / 日" value={data.grid_size ?? '—'} mono tone="accent" />
      </div>

      <Card
        title="检查清单"
        right={<Badge tone={data.ok ? 'good' : 'warn'}>{data.ok ? '✓ 总体通过' : '⚠ 存在告警'}</Badge>}
        pad
        style={{ marginBottom: 20 }}
      >
        {(data.checks?.length ?? 0) === 0 ? <Empty /> : (
          <table className="tbl">
            <thead>
              <tr>
                <th>检查项</th><th>实测值</th><th>阈值</th><th>状态</th><th>严重程度</th><th>备注</th>
              </tr>
            </thead>
            <tbody>
              {(data.checks ?? []).map((c, i) => (
                <tr key={i}>
                  <td style={{ color: color.text }}>{c.name}</td>
                  <td className="mono">{typeof c.value === 'number' ? c.value.toFixed(4) : String(c.value)}</td>
                  <td className="mono" style={{ color: color.textFaint }}>
                    {typeof c.threshold === 'number' ? c.threshold.toFixed(2) : String(c.threshold)}
                  </td>
                  <td><PassBadge pass={c.pass} trueLabel="通过" falseLabel="告警" /></td>
                  <td style={{ color: color.textMuted }}>{c.severity}</td>
                  <td style={{ color: color.textFaint, maxWidth: 300 }}>{c.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card title="缺失分钟日（样例）" pad>
        {(data.missing_dates_sample?.length ?? 0) === 0 ? (
          <div style={{ fontSize: 13, color: color.good }}>✓ 无缺失</div>
        ) : (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {(data.missing_dates_sample ?? []).map((d) => (
              <Badge key={d} tone="warn">{d}</Badge>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
};

export default DataQualityView;
