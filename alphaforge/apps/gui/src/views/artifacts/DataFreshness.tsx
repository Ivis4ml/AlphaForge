import React, { useEffect, useState } from 'react';
import { getDataFreshness } from '../../api';
import type { DataFreshness, FreshLevel, FreshNews, FreshMarket } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, Badge, MiniStat } from '../../components/ui';
import { color, font, fmtPct } from '../../theme';

type BadgeTone = 'good' | 'bad' | 'warn' | 'accent' | 'neutral';
const toneOf = (lvl: FreshLevel | undefined): BadgeTone =>
  lvl === 'good' ? 'good' : lvl === 'bad' ? 'bad' : lvl === 'warn' ? 'warn' : 'neutral';
const colorOf = (lvl: FreshLevel | undefined): string =>
  lvl === 'good' ? color.good : lvl === 'bad' ? color.bad : lvl === 'warn' ? color.warn : color.textMuted;

// 覆盖率条：已覆盖（绿）占比 + 缺口（红，仅在有缺口时）。
const CoverageBar: React.FC<{ have: number; total: number; barColor?: string }> = ({ have, total, barColor }) => {
  const pct = total > 0 ? Math.max(0, Math.min(1, have / total)) : 1;
  const miss = 1 - pct;
  return (
    <div style={{ height: 8, borderRadius: 999, background: color.surface2, overflow: 'hidden', display: 'flex' }}>
      <div style={{ width: `${pct * 100}%`, background: barColor ?? color.good, transition: 'width .6s ease' }} />
      {miss > 0.0001 && <div style={{ width: `${miss * 100}%`, background: color.badSoft, transition: 'width .6s ease' }} />}
    </div>
  );
};

const Mono: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <span style={{ fontFamily: font.mono, fontSize: 12, color: color.textFaint }}>{children}</span>
);

// 舆情卡：覆盖比对 + 实时增量补抓结果
const NewsCard: React.FC<{ news: FreshNews; refreshEnabled: boolean }> = ({ news, refreshEnabled }) => {
  const cr = news.crawl ?? ({} as FreshNews['crawl']);
  const before = news.coverage_before ?? { n_files: 0, first: null, last: null };
  const after = news.coverage_after ?? { n_files: 0, first: null, last: null };
  const lastChanged = before.last !== after.last;
  return (
    <Card pad style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
        <span style={{ fontSize: font.h3, fontWeight: 600, letterSpacing: '-0.01em' }}>舆情 · {news.source}</span>
        <Badge tone="accent">实时增量</Badge>
      </div>
      {news.dir && <Mono>{news.dir}</Mono>}

      <div>
        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, color: color.textMuted, marginBottom: 5 }}>
          <span>窗口覆盖 {news.have_days}/{news.requested_days} 日</span>
          <span style={{ color: colorOf(news.overlap_pct >= 1 ? 'good' : 'warn'), fontFamily: font.mono }}>{fmtPct(news.overlap_pct, 1)}</span>
        </div>
        <CoverageBar have={news.have_days} total={news.requested_days} />
      </div>

      <div className="metric-row" style={{ marginTop: 0, flexWrap: 'wrap' }}>
        <span className="metric-chip"><span className="mk">本地文件</span>
          <span className="mv">{before.n_files.toLocaleString()}{lastChanged ? ` → ${after.n_files.toLocaleString()}` : ''}</span></span>
        <span className="metric-chip"><span className="mk">最新日期</span>
          <span className="mv" style={{ color: lastChanged ? color.good : undefined }}>{after.last ?? '—'}</span></span>
        <span className="metric-chip"><span className="mk">缺口</span>
          <span className="mv" style={{ color: news.missing_days_after > 0 ? color.warn : color.good }}>
            {news.missing_days}{news.missing_days_after !== news.missing_days ? ` → ${news.missing_days_after}` : ''} 日</span></span>
      </div>

      {/* 增量补抓结果 */}
      <div style={{ borderTop: `0.5px solid ${color.border}`, paddingTop: 10 }}>
        {!refreshEnabled ? (
          <div style={{ fontSize: 12.5, color: color.textMuted }}>已关闭运行前增量爬取，仅做 overlap 检查。</div>
        ) : !cr.attempted ? (
          <div style={{ fontSize: 12.5, color: color.textMuted }}>窗口已完整覆盖，无需增量补抓。</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              {cr.skipped
                ? <Badge tone="warn">采集器不可用</Badge>
                : cr.cancelled
                  ? <Badge tone="warn">已取消</Badge>
                  : cr.timeout
                    ? <Badge tone="warn">采集超时</Badge>
                    : <Badge tone={cr.ok ? 'good' : 'bad'}>{cr.ok ? '✓ 增量成功' : '✕ 采集失败'}</Badge>}
              {!cr.skipped && (
                <span style={{ fontSize: 12.5, color: color.text }}>
                  补抓 <b style={{ color: color.good }}>{cr.days_fetched}</b> 天
                  {cr.items_fetched != null && <span style={{ color: color.textMuted }}> · {cr.items_fetched.toLocaleString()} 条</span>}
                  {cr.deferred_days > 0 && <span style={{ color: color.warn }}>（另 {cr.deferred_days} 天超单次上限）</span>}
                </span>
              )}
              {cr.fetched_range && <Mono>{cr.fetched_range[0]} → {cr.fetched_range[1]}</Mono>}
              {cr.elapsed_s != null && <Mono>· {cr.elapsed_s}s</Mono>}
            </div>
            {(cr.skipped || (!cr.ok && (cr.stderr_tail || cr.error))) && (
              <pre style={{ margin: 0, fontSize: 11, fontFamily: font.mono, color: cr.skipped ? color.textMuted : color.bad,
                            background: color.surface2, borderRadius: 8, padding: '8px 10px', maxHeight: 120, overflow: 'auto', whiteSpace: 'pre-wrap' }}>
                {cr.error || cr.stderr_tail}
              </pre>
            )}
          </div>
        )}
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <Badge tone={toneOf(news.verdict_level)}>{news.verdict}</Badge>
      </div>
    </Card>
  );
};

// 行情卡：只读诊断 + 抓取占位接口（预留真实 1min 源）
const MarketCard: React.FC<{ market: FreshMarket }> = ({ market }) => {
  const fetcher = market.fetcher ?? { kind: 'placeholder', status: 'unavailable', would_fetch: 0, note: '' };
  return (
    <Card pad style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
        <span style={{ fontSize: font.h3, fontWeight: 600, letterSpacing: '-0.01em' }}>行情 · {market.source}</span>
        <Badge tone="neutral">只读 · {market.resolution}</Badge>
      </div>
      {market.minute_dir && <Mono>{market.minute_dir}</Mono>}

      <div>
        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, color: color.textMuted, marginBottom: 5 }}>
          <span>交易日覆盖 {market.minute_days_available}/{market.trading_days_in_range} 日</span>
          <span style={{ color: colorOf(market.verdict_level), fontFamily: font.mono }}>{fmtPct(market.coverage_pct, 1)}</span>
        </div>
        <CoverageBar have={market.minute_days_available} total={market.trading_days_in_range} />
      </div>

      <div className="metric-row" style={{ marginTop: 0, flexWrap: 'wrap' }}>
        <span className="metric-chip"><span className="mk">交易日</span><span className="mv">{market.trading_days_in_range}</span></span>
        <span className="metric-chip"><span className="mk">已覆盖</span><span className="mv">{market.minute_days_available}</span></span>
        <span className="metric-chip"><span className="mk">缺口</span>
          <span className="mv" style={{ color: market.minute_days_missing > 0 ? color.warn : color.good }}>{market.minute_days_missing} 日</span></span>
      </div>

      {/* 抓取接口（15min 占位 / 1min 真实抓取） */}
      <div style={{ borderTop: `0.5px solid ${color.border}`, paddingTop: 10, display: 'flex', flexDirection: 'column', gap: 6 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <Badge tone={fetcher.status === 'ok' ? 'good' : fetcher.status === 'partial' ? 'warn'
                       : (fetcher.status === 'DATA_GAP' || fetcher.status === 'data_gap') ? 'warn' : 'neutral'}>
            抓取接口 · {fetcher.status}
          </Badge>
          {(fetcher.fetched_dates?.length ?? 0) > 0 && (
            <span style={{ fontSize: 12.5, color: color.text }}>
              已抓 <b style={{ color: color.good }}>{fetcher.fetched_dates!.length}</b> 日 · {fetcher.n_symbols ?? 0}/{fetcher.requested_symbols ?? '—'} 只
              {(fetcher.symbol_errors ?? 0) > 0 && (
                <span style={{ color: color.warn }}> · {fetcher.symbol_errors} 失败</span>
              )}
            </span>
          )}
          {(fetcher.fetched_dates?.length ?? 0) === 0 && fetcher.would_fetch > 0 && (
            <span style={{ fontSize: 12.5, color: color.textMuted }}>待补 {fetcher.would_fetch} 日</span>
          )}
        </div>
        <div style={{ fontSize: 11.5, color: color.textFaint, lineHeight: 1.6 }}>{fetcher.note}</div>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <Badge tone={toneOf(market.verdict_level)}>{market.verdict}</Badge>
      </div>
    </Card>
  );
};

const DataFreshnessView: React.FC<{ runId: string }> = ({ runId }) => {
  const [data, setData] = useState<DataFreshness | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getDataFreshness(runId).then((d) => {
      setData(d && !d.error ? d : null);
      setLoading(false);
    });
  }, [runId]);

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (!data) return <div className="artifact-pane"><Empty msg="该运行无数据新鲜度记录" /></div>;

  const { news, market, window: win } = data;
  return (
    <div className="artifact-pane">
      {/* 顶部：标题 + 窗口 + 总体结论 */}
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 12, flexWrap: 'wrap', marginBottom: 4 }}>
        <h2 style={{ fontSize: font.h1, fontWeight: 700, letterSpacing: '-0.02em', margin: 0 }}>数据新鲜度 · Overlap</h2>
        <span style={{ fontSize: 12.5, color: color.textFaint, fontFamily: font.mono }}>
          {win.start} ~ {win.end}{win.effective_end && win.effective_end !== win.end ? `（实际截至 ${win.effective_end}）` : ''}
        </span>
      </div>
      <div style={{ display: 'flex', gap: 8, marginBottom: 16, flexWrap: 'wrap', alignItems: 'center' }}>
        <Badge tone={toneOf(data.level)}>{data.headline}</Badge>
        <Badge tone={data.refresh_enabled ? 'accent' : 'neutral'}>{data.refresh_enabled ? `运行前增量（上限 ${data.cap_days} 天）` : '仅检查不增量'}</Badge>
        <span style={{ fontSize: 11.5, color: color.textFaint, fontFamily: font.mono }}>截至 {win.today}</span>
      </div>

      {/* 关键指标 */}
      <div className="grid grid-3" style={{ marginBottom: 16 }}>
        <MiniStat label="舆情覆盖" value={fmtPct(news.overlap_pct, 1)} tone={news.overlap_pct >= 1 ? 'good' : 'default'} />
        <MiniStat label="舆情增量" value={`${news.crawl.days_fetched} 天`} tone={news.crawl.days_fetched > 0 ? 'good' : 'default'} />
        <MiniStat label="行情覆盖" value={fmtPct(market.coverage_pct, 1)} tone={market.minute_days_missing === 0 ? 'good' : 'default'} />
      </div>

      {/* 两路数据卡 */}
      <div className="grid grid-2" style={{ marginBottom: 16 }}>
        <NewsCard news={news} refreshEnabled={data.refresh_enabled} />
        <MarketCard market={market} />
      </div>

      {/* 说明 */}
      <div style={{ fontSize: 12.5, color: color.textFaint, lineHeight: 1.7, letterSpacing: '-0.005em',
                    borderLeft: `3px solid ${color.border}`, paddingLeft: 12 }}>
        每次分析运行前实时比对窗口需求与本地数据覆盖（overlap），据当前数据状况决定是否增量更新。
        舆情（财联社电报）可在本机实时增量补抓——补齐窗口缺口并向今天方向补最近尾部，单次上限 {data.cap_days} 天；
        行情为 remote_db 只读镜像，仅诊断覆盖与缺口，抓取走占位接口（DATA_GAP），为未来真实 1 分钟数据源预留接入点。
      </div>
    </div>
  );
};

export default DataFreshnessView;
