import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getMinute } from '../../api';
import type { MinuteResponse, MinuteBar } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Empty, Badge } from '../../components/ui';
import { color, font, fmt } from '../../theme';
import { tooltipStyle } from '../../chart';

interface Props {
  symbol: string;
  name?: string;
  date: string;
  sellDate?: string | null;
  buyTime: string;
  sellTime: string;
  onClose: () => void;
}

// 单日分钟线蜡烛图：ECharts candlestick 数据约定为 [open, close, low, high]。
function candleOption(
  bars: MinuteBar[],
  markMinute: string,
  markLabel: string,
  markColor: string,
) {
  const minutes = bars.map((b: MinuteBar) => b.minute);
  const data = bars.map((b: MinuteBar) => [b.open, b.close, b.low, b.high]);
  return {
    backgroundColor: 'transparent',
    textStyle: { fontFamily: font.sans },
    tooltip: {
      trigger: 'axis' as const,
      axisPointer: { type: 'cross' as const },
      ...tooltipStyle,
      formatter: (ps: { dataIndex: number }[]) => {
        const b = bars[ps[0]?.dataIndex ?? 0];
        if (!b) return '';
        return `${b.minute}<br/>开 ${fmt(b.open, 2)} · 收 ${fmt(b.close, 2)}<br/>高 ${fmt(b.high, 2)} · 低 ${fmt(b.low, 2)}`;
      },
    },
    grid: { top: 48, bottom: 56, left: 8, right: 24, containLabel: true },
    xAxis: {
      type: 'category' as const,
      data: minutes,
      boundaryGap: true,
      axisLabel: {
        color: color.textFaint,
        fontSize: 10,
        rotate: 45,
        margin: 10,
        hideOverlap: true,
        interval: Math.max(1, Math.ceil(minutes.length / 10)),
        fontFamily: font.mono,
      },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value' as const,
      scale: true,
      axisLabel: { color: color.textMuted, fontSize: 11, fontFamily: font.mono },
      axisLine: { show: false },
      splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } },
    },
    series: [
      {
        type: 'candlestick' as const,
        data,
        itemStyle: {
          color: color.good,
          color0: color.bad,
          borderColor: color.good,
          borderColor0: color.bad,
        },
        markLine: {
          silent: true,
          symbol: 'none',
          lineStyle: { color: markColor, type: 'solid' as const, width: 1.5 },
          label: { show: false },   // 文字由 markPoint 的 pin 承担，避免与 pin 标签上下挤叠
          data: minutes.indexOf(markMinute) >= 0 ? [{ xAxis: markMinute }] : [],
        },
        markPoint: {
          symbol: 'pin' as const,
          symbolSize: 36,
          itemStyle: { color: markColor },
          label: { show: true, color: '#fff', fontSize: 10, fontWeight: 700 },
          data:
            minutes.indexOf(markMinute) >= 0
              ? [{ name: markLabel, coord: [markMinute, bars[minutes.indexOf(markMinute)]?.high ?? 0], value: markLabel }]
              : [],
        },
      },
    ],
  };
}

const MinuteChart: React.FC<Props> = ({ symbol, name, date, sellDate, buyTime, sellTime, onClose }) => {
  const [buyRes, setBuyRes] = useState<MinuteResponse | null>(null);
  const [sellRes, setSellRes] = useState<MinuteResponse | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    const tasks: Promise<MinuteResponse | null>[] = [getMinute(symbol, date)];
    if (sellDate) tasks.push(getMinute(symbol, sellDate));
    Promise.all(tasks).then((rs: (MinuteResponse | null)[]) => {
      if (!alive) return;
      setBuyRes(rs[0] ?? null);
      setSellRes(sellDate ? rs[1] ?? null : null);
      setLoading(false);
    });
    return () => {
      alive = false;
    };
  }, [symbol, date, sellDate]);

  const validBars = (r: MinuteResponse | null): MinuteBar[] =>
    r && !r.error && Array.isArray(r.bars) ? r.bars : [];

  const buyBars = validBars(buyRes);
  const sellBars = validBars(sellRes);

  const CHART_HEIGHT = 280;

  const panel = (
    label: React.ReactNode,
    bars: MinuteBar[],
    markMinute: string,
    markLabel: string,
    markColor: string,
  ) => (
    <div
      className="card card-pad"
      style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}
    >
      <div className="card-title" style={{ marginBottom: 8 }}>{label}</div>
      {bars.length > 0 ? (
        <ReactECharts
          option={candleOption(bars, markMinute, markLabel, markColor)}
          style={{ height: CHART_HEIGHT }}
        />
      ) : (
        <div
          style={{
            height: CHART_HEIGHT,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
          }}
        >
          <Empty msg="该交易日无分钟线数据" />
        </div>
      )}
    </div>
  );

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e: React.MouseEvent) => e.stopPropagation()}>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
            marginBottom: 16,
          }}
        >
          <div>
            <div style={{ fontSize: 17, fontWeight: 700, letterSpacing: '-0.015em', color: color.text }}>
              {name ?? symbol}（{symbol}）分钟线
            </div>
            <div style={{ fontSize: 12, color: color.textFaint, marginTop: 3 }}>
              买点 {buyTime} · 卖点 {sellTime}（基于分钟线的盘中走势）
            </div>
          </div>
          <button
            onClick={onClose}
            aria-label="关闭"
            style={{
              border: 'none',
              background: color.surface2,
              color: color.textMuted,
              width: 30,
              height: 30,
              borderRadius: 8,
              cursor: 'pointer',
              fontSize: 15,
              lineHeight: '30px',
            }}
          >
            ✕
          </button>
        </div>

        {loading ? (
          <LoadingSpinner />
        ) : (
          <div style={{ display: 'flex', alignItems: 'stretch', gap: 14, flexWrap: 'wrap' }}>
            {panel(
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                <Badge tone="good">买入日</Badge>
                <span className="mono" style={{ fontSize: 12, color: color.textMuted }}>{date}</span>
              </span>,
              buyBars,
              buyTime,
              '买入',
              color.good,
            )}
            {sellDate &&
              panel(
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                  <Badge tone="bad">卖出日</Badge>
                  <span className="mono" style={{ fontSize: 12, color: color.textMuted }}>{sellDate}</span>
                </span>,
                sellBars,
                sellTime,
                '卖出',
                color.bad,
              )}
          </div>
        )}

        <div style={{ marginTop: 14, fontSize: 11.5, color: color.textFaint, lineHeight: 1.6 }}>
          蜡烛<span style={{ color: color.good }}>绿</span>为收高于开、<span style={{ color: color.bad }}>红</span>为收低于开；
          竖线标记买卖时点。分辨率受限于可得分钟数据，仅用于说明盘中执行位置。
        </div>
      </div>
    </div>
  );
};

export default MinuteChart;
