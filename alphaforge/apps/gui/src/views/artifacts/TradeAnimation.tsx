import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getTradeTape, getFactorCombo } from '../../api';
import type { TradeTape, TradeDay, TapePosition, TapeBlocked } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, Badge, MiniStat } from '../../components/ui';
import { color, font, fmtPct, fmtSigned } from '../../theme';
import { baseOption, categoryAxis, valueAxis, tooltipStyle } from '../../chart';
import MinuteChart from './MinuteChart';

interface Props {
  runId: string;
}

// 由各日组合收益连乘得到的累计收益序列（百分比，0 起点）。
function cumReturn(days: TradeDay[]): number[] {
  let acc = 1;
  return days.map((d: TradeDay) => {
    acc *= 1 + (d.portfolio_return ?? 0);
    return acc - 1;
  });
}

const PLAY_INTERVAL = 1100;

const TradeAnimation: React.FC<Props> = ({ runId }) => {
  const [tape, setTape] = useState<TradeTape | null>(null);
  const [bundle, setBundle] = useState<TradeTape | null>(null);   // 多策略选择卡（存在 tapes 时）
  const [selId, setSelId] = useState<string>('');
  const [loading, setLoading] = useState(true);
  const [dayIndex, setDayIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [modal, setModal] = useState<{ symbol: string; name: string } | null>(null);
  // 组合来源：新 run 的每个组合 tape 自带 src（both 模式 GRPO/MCTS 混合）；旧 run 的 tape 把 "GRPO" 烤死，
  // 此时按运行搜索模式权威判定（factor_combo.config.search_mode/comparison）作为兜底覆盖。
  const [comboSrc, setComboSrc] = useState('GRPO');
  const [selSrc, setSelSrc] = useState<string | undefined>(undefined);   // 当前所选 tape 的来源（优先于全局兜底）
  useEffect(() => {
    let alive = true;
    getFactorCombo(runId).then((c) => {
      if (!alive || !c || c.error) return;
      const cmp = c.comparison;
      const isBoth = !!(cmp?.grpo && cmp?.grpo_mcts);
      const src = isBoth ? (cmp?.winner === 'grpo_mcts' ? 'MCTS' : 'GRPO') : (c.config?.search_mode === 'grpo_mcts' ? 'MCTS' : 'GRPO');
      setComboSrc(src);
    });
    return () => { alive = false; };
  }, [runId]);
  const fixSrc = (s: string, src?: string) => {
    const v = src || selSrc || comboSrc;
    return s.replace(/（(?:GRPO|MCTS)·/, `（${v}·`).replace(/^(?:GRPO|MCTS) 组合/, `${v} 组合`);
  };

  useEffect(() => {
    let alive = true;
    setLoading(true);
    getTradeTape(runId).then((d: TradeTape | null) => {
      if (!alive) return;
      if (d && d.tapes && d.tapes.length) {           // bundle：多策略
        setBundle(d);
        const pid = d.primary_id || d.tapes[0].id;
        const entry = d.tapes.find((t) => t.id === pid) || d.tapes[0];
        setSelId(pid);
        setTape(entry.tape);
        setSelSrc(entry.src);
      } else {                                          // 单策略（向后兼容）
        setBundle(null);
        setTape(d && !d.error ? d : null);
        setSelSrc(undefined);
      }
      setDayIndex(0);
      setPlaying(false);
      setLoading(false);
    });
    return () => {
      alive = false;
    };
  }, [runId]);

  const pickTape = (id: string) => {
    const entry = bundle?.tapes?.find((t) => t.id === id);
    if (!entry) return;
    setSelId(id);
    setTape(entry.tape);
    setSelSrc(entry.src);
    setDayIndex(0);
    setPlaying(false);
  };

  const days: TradeDay[] = tape?.days ?? [];

  // 自动播放：每 ~1100ms 前进一日，到末尾停止。
  useEffect(() => {
    if (!playing || days.length === 0) return;
    const timer = setInterval(() => {
      setDayIndex((prev: number) => {
        if (prev >= days.length - 1) {
          setPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, PLAY_INTERVAL);
    return () => clearInterval(timer);
  }, [playing, days.length]);

  if (loading) return <LoadingSpinner />;
  if (!tape || days.length === 0) return <Empty msg="该运行无交易明细数据" />;

  const day: TradeDay = days[Math.min(dayIndex, days.length - 1)];
  const positions: TapePosition[] = day.positions ?? [];
  const blocked: TapeBlocked[] = day.blocked_buy_examples ?? [];
  const dayKey = `${dayIndex}-${day.trade_date}`;

  const cum = cumReturn(days);
  const cumNow = cum[Math.min(dayIndex, cum.length - 1)] ?? 0;

  // 全池等权基准（长仓市场暴露）：按 trade_date 对齐，区分因子超额与市场漂移
  const benchMap = new Map((bundle?.benchmark ?? []).map((b) => [b.trade_date, b.ret]));
  const hasBench = (bundle?.benchmark?.length ?? 0) > 0;
  const benchCum = (() => { let acc = 1; return days.map((d) => { acc *= 1 + (benchMap.get(d.trade_date) ?? 0); return acc - 1; }); })();
  const benchNow = benchCum[Math.min(dayIndex, benchCum.length - 1)] ?? 0;
  const excessNow = cumNow - benchNow;

  const factorId = tape.factor_id ?? tape.factor ?? '未知因子';
  const topPct = Math.round(tape.top_quantile * 100);

  const cumChart = baseOption({
    tooltip: {
      trigger: 'axis' as const,
      ...tooltipStyle,
      formatter: (ps: { dataIndex: number }[]) => {
        const i = ps[0]?.dataIndex ?? 0;
        const base = `${days[i]?.trade_date ?? ''}<br/>策略累计：${fmtSigned((cum[i] ?? 0) * 100, 2)}%<br/>当日组合：${fmtSigned((days[i]?.portfolio_return ?? 0) * 100, 2)}%`;
        return hasBench ? `${base}<br/>全池等权：${fmtSigned((benchCum[i] ?? 0) * 100, 2)}%<br/>超额：${fmtSigned(((cum[i] ?? 0) - (benchCum[i] ?? 0)) * 100, 2)}%` : base;
      },
    },
    legend: hasBench ? { data: ['策略累计', '全池等权(基准)'], top: 0, textStyle: { color: color.textMuted, fontSize: 11 }, itemWidth: 14, itemHeight: 8 } : undefined,
    grid: { top: hasBench ? 30 : 20, bottom: 56, left: 64, right: 24, containLabel: true },
    xAxis: {
      ...categoryAxis(days.map((d: TradeDay) => d.trade_date), 45),
      axisLabel: { color: color.textMuted, fontSize: 11, fontFamily: font.sans, rotate: 45,
        hideOverlap: true, interval: Math.max(0, Math.ceil(days.length / 12) - 1) },
    },
    yAxis: valueAxis('累计收益 (%)'),
    series: [
      {
        name: '策略累计',
        type: 'line' as const,
        smooth: true,
        showSymbol: false,
        data: cum.map((v: number) => parseFloat((v * 100).toFixed(3))),
        lineStyle: { color: color.accent, width: 2 },
        areaStyle: { color: color.accentSoft },
        markLine: {
          silent: true,
          symbol: 'none',
          lineStyle: { color: color.warn, type: 'dashed' as const, width: 1.5 },
          label: { show: true, formatter: () => days[dayIndex]?.trade_date ?? '',
            color: color.warn, fontSize: 10, fontFamily: font.sans, position: 'insideEndTop' as const },
          data: [{ xAxis: dayIndex }],
        },
      },
      ...(hasBench ? [{
        name: '全池等权(基准)',
        type: 'line' as const,
        smooth: true,
        showSymbol: false,
        data: benchCum.map((v: number) => parseFloat((v * 100).toFixed(3))),
        lineStyle: { color: color.textFaint, width: 1.5, type: 'dashed' as const },
      }] : []),
    ],
  });

  const stepLabel = (num: string, text: React.ReactNode) => (
    <div className="flow-stage-label">
      <span className="flow-step-num">{num}</span>
      {text}
    </div>
  );

  return (
    <div>
      {/* 多策略选择：找到的全部有效因子/组合，按 单因子/GRPO/MCTS 分组下拉（紧凑、可展开，替代横滑 tab） */}
      {bundle?.tapes && bundle.tapes.length > 1 && (() => {
        const tapes = bundle.tapes;
        const optLabel = (t: NonNullable<TradeTape['tapes']>[number]) => (t.kind === 'combo' ? fixSrc(t.label, t.src) : t.label);
        const singles = tapes.filter((t) => t.kind === 'single');
        const combos = tapes.filter((t) => t.kind === 'combo');
        const grpo = combos.filter((t) => (t.src || comboSrc) === 'GRPO');
        const mcts = combos.filter((t) => (t.src || comboSrc) === 'MCTS');
        return (
          <Card pad style={{ marginBottom: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <span style={{ fontSize: 12, color: color.textMuted, whiteSpace: 'nowrap' }}>找到的策略</span>
              <select className="input" style={{ flex: 1, minWidth: 240, maxWidth: 600 }} value={selId}
                      onChange={(e) => pickTape(e.target.value)} aria-label="选择策略回看">
                {singles.length > 0 && (
                  <optgroup label={`单因子（${singles.length}）`}>
                    {singles.map((t) => <option key={t.id} value={t.id}>{optLabel(t)}</option>)}
                  </optgroup>
                )}
                {grpo.length > 0 && (
                  <optgroup label={`GRPO 组合（${grpo.length}）`}>
                    {grpo.map((t) => <option key={t.id} value={t.id}>{optLabel(t)}</option>)}
                  </optgroup>
                )}
                {mcts.length > 0 && (
                  <optgroup label={`MCTS 组合（${mcts.length}）`}>
                    {mcts.map((t) => <option key={t.id} value={t.id}>{optLabel(t)}</option>)}
                  </optgroup>
                )}
              </select>
              <span style={{ fontSize: 11.5, color: color.textFaint, whiteSpace: 'nowrap' }}>共 {tapes.length} 个</span>
            </div>
          </Card>
        );
      })()}

      {/* 头卡 */}
      <Card pad style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, flexWrap: 'wrap', marginBottom: 6 }}>
          <span style={{ fontSize: 18, fontWeight: 700, letterSpacing: '-0.015em', color: color.text, wordBreak: 'break-word', overflowWrap: 'anywhere', minWidth: 0 }}>{factorId}</span>
          <Badge tone="accent">买 {tape.buy_time} → 次日卖 {tape.sell_time} · top{topPct}%</Badge>
          {tape.caliber_version && <Badge tone="neutral">口径 {tape.caliber_version}</Badge>}
          {tape.resolution && <Badge tone="neutral">分辨率 {tape.resolution}</Badge>}
        </div>
        {tape.mechanism && (
          <div style={{ fontSize: 13.5, color: color.textMuted, lineHeight: 1.6, marginBottom: 6 }}>{fixSrc(tape.mechanism)}</div>
        )}
        {tape.formula && (
          <div className="mono" style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 14, wordBreak: 'break-word', overflowWrap: 'anywhere', lineHeight: 1.6 }}>
            ◆ {tape.formula}
            {tape.direction != null && (
              <span style={{ marginLeft: 10 }}>方向 {tape.direction >= 0 ? '↑ 正向' : '↓ 反向'}</span>
            )}
          </div>
        )}
        <div className="grid grid-4">
          <MiniStat label="毛日收益" value={fmtPct(tape.overall?.mean_return, 3)} tone={(tape.overall?.mean_return ?? 0) >= 0 ? 'good' : 'bad'} />
          <MiniStat label={`净日收益(扣${tape.cost_bps ?? 20}bp)`} value={fmtPct(tape.overall?.net_mean_return, 3)} tone={(tape.overall?.net_mean_return ?? 0) >= 0 ? 'good' : 'bad'} />
          <MiniStat label="胜率" value={fmtPct(tape.overall?.win_rate, 1)} tone="accent" />
          <MiniStat label="累计(毛)" value={fmtSigned(cumNow * 100, 2) + '%'} tone={cumNow >= 0 ? 'good' : 'bad'} />
        </div>
      </Card>

      {/* 关键机制说明条 */}
      <div className="think-bubble" style={{ marginBottom: 16 }}>
        <span className="think-kicker">✦ 交易机制</span>
        每个交易日在买点 {tape.buy_time} 选取因子排名前 {topPct}% 且当时<strong>可买</strong>（非涨停封板）的股票，等权买入；
        次日同一时点 {tape.sell_time} 全部卖出，持有一日。卖出严格依赖买入是否成交：涨停封板的股票不进入篮子，
        也就没有对应的卖出；若卖点遇跌停无法成交，则顺延到当日下一个可成交 bar（顺延）。
      </div>

      {/* 日步进器 */}
      <Card pad style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
          <button
            onClick={() => setPlaying((p: boolean) => !p)}
            style={{
              border: 'none',
              background: playing ? color.warnSoft : color.accentSoft,
              color: playing ? color.warn : color.accent,
              padding: '6px 14px',
              borderRadius: 8,
              cursor: 'pointer',
              fontSize: 13,
              fontWeight: 600,
            }}
          >
            {playing ? '⏸ 暂停' : '▸ 播放'}
          </button>
          <button className="btn-ghost"
            onClick={() => { setPlaying(false); setDayIndex((i: number) => Math.max(0, i - 1)); }}
            disabled={dayIndex === 0}>
            ← 上一日
          </button>
          <button className="btn-ghost"
            onClick={() => { setPlaying(false); setDayIndex((i: number) => Math.min(days.length - 1, i + 1)); }}
            disabled={dayIndex >= days.length - 1}>
            下一日 →
          </button>
          <input
            type="range"
            min={0}
            max={days.length - 1}
            value={dayIndex}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) => { setPlaying(false); setDayIndex(parseInt(e.target.value, 10)); }}
            style={{ flex: 1, minWidth: 140, accentColor: color.accent }}
          />
          <span className="mono" style={{ fontSize: 13, color: color.textMuted, minWidth: 150, textAlign: 'right' }}>
            {day.trade_date} → {day.sell_date ?? '—'}
            <span style={{ color: color.textFaint }}>（{dayIndex + 1}/{days.length}）</span>
          </span>
        </div>
      </Card>

      {/* 当日三阶段流 */}
      <Card pad style={{ marginBottom: 16 }}>
        <div className="tape-flow">
          {/* 阶段一：买入篮子 */}
          <div>
            {stepLabel('①', <>买入篮子（{day.trade_date} {tape.buy_time}）：选中 {day.n_picked} 只，排除 {day.n_blocked_buy} 只涨停封板</>)}
            <div className="pos-grid">
              {positions.map((p: TapePosition, i: number) => (
                <div
                  key={`${dayKey}-buy-${p.symbol}`}
                  className="pos-chip clickable"
                  style={{ animationDelay: `${Math.min(i, 30) * 12}ms` }}
                  onClick={() => setModal({ symbol: p.symbol, name: p.name })}
                  title="查看分钟线"
                >
                  <span className="pos-name">{p.name}</span>
                  <span className="pos-sub">{p.symbol} · 分位 {fmtPct(p.rank_pct, 1)}</span>
                </div>
              ))}
              {blocked.map((b: TapeBlocked) => (
                <div key={`${dayKey}-blk-${b.symbol}`} className="pos-chip blocked" title={b.reason}>
                  <span className="pos-name">{b.name}</span>
                  <span className="pos-sub" style={{ color: color.warn }}>涨停禁买</span>
                </div>
              ))}
            </div>
          </div>

          {/* 阶段二：持有 */}
          <div>
            {stepLabel('②', <>持有 1 日：{day.trade_date} → {day.sell_date ?? '—'}</>)}
            <div style={{ fontSize: 12.5, color: color.textFaint }}>
              篮子等权持有，期间不调仓；次日同一时点统一卖出。
            </div>
          </div>

          {/* 阶段三：次日卖出结果 */}
          <div>
            {stepLabel('③', <>次日卖出结果（{day.sell_date ?? '—'} {tape.sell_time}）：成交 {day.n_sold} 只，顺延 {day.n_postponed} 只</>)}
            <div className="pos-grid">
              {positions.map((p: TapePosition) => {
                const ret = p.ret;
                const up = (ret ?? 0) >= 0;
                return (
                  <div key={`${dayKey}-sell-${p.symbol}`} className={`pos-chip ${up ? 'up' : 'down'}`}>
                    <span className="pos-name" style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                      {p.name}
                      {p.sell_status === 'postponed' && <span className="tag-postpone">顺延</span>}
                      {p.sell_status === 'unfilled' && <span className="tag-postpone" style={{ background: color.badSoft, color: color.bad }}>未成交</span>}
                    </span>
                    <span className="pos-ret" style={{ color: ret == null ? color.textFaint : up ? color.good : color.bad }}>
                      {ret == null ? '—' : `${up ? '↑' : '↓'} ${fmtSigned(ret * 100, 2)}%`}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        {/* 当日统计行 */}
        <div className="metric-row">
          <span className="metric-chip"><span className="mk">买入</span><span className="mv">{day.n_picked}</span></span>
          <span className="metric-chip"><span className="mk">卖出</span><span className="mv">{day.n_sold}</span></span>
          <span className="metric-chip warn"><span className="mk">顺延</span><span className="mv">{day.n_postponed}</span></span>
          <span className="metric-chip warn"><span className="mk">禁买</span><span className="mv">{day.n_blocked_buy}</span></span>
          <span className={`metric-chip ${(day.portfolio_return ?? 0) >= 0 ? 'good' : 'bad'}`}>
            <span className="mk">当日组合收益</span>
            <span className="mv">{fmtSigned((day.portfolio_return ?? 0) * 100, 2)}%</span>
          </span>
        </div>
      </Card>

      {/* 累计收益曲线 */}
      <Card title="累计收益曲线" hint="长仓回放：含市场涨跌；虚线为全池等权基准" pad style={{ marginBottom: 16 }}>
        {hasBench && (
          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', fontSize: 12, marginBottom: 8 }}>
            <span style={{ color: color.textMuted }}>策略累计 <b style={{ color: cumNow >= 0 ? color.good : color.bad }}>{fmtSigned(cumNow * 100, 2)}%</b></span>
            <span style={{ color: color.textMuted }}>全池等权 <b style={{ color: benchNow >= 0 ? color.good : color.bad }}>{fmtSigned(benchNow * 100, 2)}%</b></span>
            <span style={{ color: color.textMuted }}>超额(对基准) <b style={{ color: excessNow >= 0 ? color.good : color.bad }}>{fmtSigned(excessNow * 100, 2)}%</b></span>
          </div>
        )}
        <ReactECharts option={cumChart} style={{ height: 260 }} />
        {hasBench && (
          <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 8, lineHeight: 1.6 }}>
            这是【长仓】回放（买入 top{topPct}% 持有），含全市场涨跌暴露。若策略线与基准线一起向下，是市场整体在跌；
            因子的真实价值看【超额】（策略相对全池等权的差）。组合搜索优化的是横截面（市场中性）信号，与长仓绝对收益是两个口径。
          </div>
        )}
      </Card>

      {/* caveat */}
      <div style={{ fontSize: 11.5, color: color.textFaint, lineHeight: 1.6, margin: '0 4px' }}>
        ⚠ {tape.caveat ?? '收益按复权价计算（故买价数值偏大属正常），涨跌停判定用不复权价；卖出严格依赖买入成立。'}
      </div>

      {modal && (
        <MinuteChart
          symbol={modal.symbol}
          name={modal.name}
          date={day.trade_date}
          sellDate={day.sell_date}
          buyTime={tape.buy_time}
          sellTime={tape.sell_time}
          onClose={() => setModal(null)}
        />
      )}
    </div>
  );
};

export default TradeAnimation;
