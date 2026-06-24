import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getNewsDigest } from '../../api';
import type { NewsDigest, NewsTheme, NewsHeadline } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, Badge, MiniStat } from '../../components/ui';
import { color, font, fmt, fmtSigned, modelShort } from '../../theme';
import { tooltipStyle } from '../../chart';

const NewsThinking: React.FC<{ runId: string }> = ({ runId }) => {
  const [data, setData] = useState<NewsDigest | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getNewsDigest(runId).then((d: NewsDigest | null) => {
      setData(d && !d.error ? d : null);
      setLoading(false);
    });
  }, [runId]);

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (!data || !data.available) {
    return <div className="artifact-pane"><Empty msg="该运行无舆情摘要数据" /></div>;
  }

  const themes: NewsTheme[] = data.themes ?? [];
  const timeline = data.timeline ?? [];
  const headlines: NewsHeadline[] = data.headlines ?? [];
  const thinking: string[] = data.thinking ?? [];

  // 题材趋势徽章着色
  const trendTone = (trend: string): 'good' | 'bad' | 'neutral' => {
    switch (trend) {
      case '升温':
        return 'good';
      case '降温':
        return 'bad';
      default:
        return 'neutral';
    }
  };

  // 极性着色：正绿、负红、零中性
  const polarityColor = (v: number): string => {
    if (v > 0) return color.good;
    if (v < 0) return color.bad;
    return color.textMuted;
  };
  const polarityLabel = (v: number): string => {
    if (v > 0) return '偏多';
    if (v < 0) return '偏空';
    return '中性';
  };

  // 标题去除占位 "nan"
  const cleanTitle = (t: string): string => (t === 'nan' || !t ? '（无标题）' : t);

  // 题材情绪迷你折线（无坐标轴标签）
  const sparkOption = (theme: NewsTheme) => {
    const spark = theme.spark ?? [];
    return {
      backgroundColor: 'transparent',
      textStyle: { fontFamily: font.sans },
      tooltip: {
        trigger: 'axis' as const,
        ...tooltipStyle,
        formatter: (ps: { dataIndex: number }[]) => {
          const pt = spark[ps[0]?.dataIndex ?? 0];
          if (!pt) return '';
          return `${pt.date}<br/>电报 ${pt.count} 条 · 情绪 ${fmtSigned(pt.sentiment, 2)}`;
        },
      },
      grid: { top: 10, bottom: 8, left: 8, right: 8, containLabel: false },
      xAxis: {
        type: 'category' as const,
        data: spark.map((s) => s.date),
        show: false,
        boundaryGap: false,
      },
      yAxis: { type: 'value' as const, show: false, scale: true, boundaryGap: ['15%', '15%'] as [string, string] },
      series: [
        {
          type: 'line' as const,
          data: spark.map((s) => s.sentiment),
          smooth: true,
          showSymbol: false,
          lineStyle: { color: color.accent, width: 2 },
          areaStyle: { color: color.accentSoft },
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 },
            data: [{ yAxis: 0 }],
            label: { show: false },
          },
        },
      ],
    };
  };

  // 整体情绪时间线：柱=电报数（右轴、中性色），线=情绪（左轴、accent、含 0 基线）
  const timelineOption = () => ({
    backgroundColor: 'transparent',
    textStyle: { fontFamily: font.sans },
    tooltip: {
      trigger: 'axis' as const,
      ...tooltipStyle,
      formatter: (ps: { dataIndex: number }[]) => {
        const pt = timeline[ps[0]?.dataIndex ?? 0];
        if (!pt) return '';
        return `${pt.date}<br/>电报 ${pt.count} 条 · 情绪 ${fmtSigned(pt.sentiment, 3)}`;
      },
    },
    legend: {
      data: ['情绪', '电报数'],
      textStyle: { color: color.textMuted, fontSize: 11, fontFamily: font.sans },
      icon: 'roundRect',
      itemWidth: 12,
      itemHeight: 8,
      top: 0,
      right: 0,
    },
    grid: { top: 34, bottom: 56, left: 56, right: 56, containLabel: true },
    xAxis: {
      type: 'category' as const,
      data: timeline.map((t) => t.date),
      axisLabel: {
        color: color.textFaint,
        fontSize: 10,
        rotate: timeline.length <= 14 ? 0 : 40,
        interval: timeline.length <= 14 ? 0 : Math.ceil(timeline.length / 14),
        fontFamily: font.mono,
      },
      axisLine: { lineStyle: { color: color.border } },
      axisTick: { show: false },
    },
    yAxis: [
      {
        type: 'value' as const,
        name: '情绪',
        position: 'left' as const,
        nameTextStyle: { color: color.textFaint, fontSize: 11, fontFamily: font.sans },
        axisLabel: { color: color.textMuted, fontSize: 11, fontFamily: font.sans },
        axisLine: { show: false },
        splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } },
      },
      {
        type: 'value' as const,
        name: '电报数',
        position: 'right' as const,
        nameTextStyle: { color: color.textFaint, fontSize: 11, fontFamily: font.sans },
        axisLabel: { color: color.textFaint, fontSize: 11, fontFamily: font.sans },
        axisLine: { show: false },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: '电报数',
        type: 'bar' as const,
        yAxisIndex: 1,
        barWidth: '60%',
        data: timeline.map((t) => t.count),
        itemStyle: { color: color.surface2, borderRadius: [3, 3, 0, 0] as [number, number, number, number] },
        z: 1,
      },
      {
        name: '情绪',
        type: 'line' as const,
        yAxisIndex: 0,
        smooth: true,
        showSymbol: false,
        data: timeline.map((t) => t.sentiment),
        lineStyle: { color: color.accent, width: 2 },
        markLine: {
          silent: true,
          symbol: 'none',
          lineStyle: { color: color.borderStrong, type: 'dashed' as const },
          data: [{ yAxis: 0 }],
          label: { show: false },
        },
        z: 2,
      },
    ],
  });

  return (
    <div className="artifact-pane">
      {/* 顶部：标题 + 关键统计 + provider / used_llm 徽章 */}
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 12, flexWrap: 'wrap', marginBottom: 4 }}>
        <h2 style={{ fontSize: font.h1, fontWeight: 700, letterSpacing: '-0.02em', margin: 0 }}>舆情 thinking</h2>
        <span style={{ fontSize: 12.5, color: color.textFaint, fontFamily: font.mono }}>
          {data.range?.[0] ?? ''} ~ {data.range?.[1] ?? ''}
        </span>
      </div>
      <div style={{ display: 'flex', gap: 8, marginBottom: 16, flexWrap: 'wrap' }}>
        <Badge tone={data.used_llm ? 'accent' : 'neutral'}>
          {data.used_llm ? `✦ LLM 摘要${data.summary_model ? ` · ${modelShort(data.summary_model)}` : ''}` : '词典法'}
        </Badge>
        {(data.n_titled ?? 0) > 0 && (
          <Badge tone="accent">✦ {data.n_titled} 条 AI 拟题{data.title_model ? `（${data.title_model}）` : ''}</Badge>
        )}
      </div>

      <div className="grid grid-3" style={{ marginBottom: 16 }}>
        <MiniStat label="电报数" value={(data.n_news ?? 0).toLocaleString()} tone="accent" />
        <MiniStat label="覆盖交易日" value={data.n_days ?? 0} />
        <MiniStat label="题材数" value={themes.length} />
      </div>

      {/* 思考过程：逐条 think-bubble，错峰淡入 */}
      {thinking.length > 0 && (
        <Card title="思考过程" hint="基于抓取电报的逐步推理" pad style={{ marginBottom: 16 }}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12, marginTop: 4 }}>
            {thinking.map((t: string, i: number) => (
              <div
                key={i}
                className="think-bubble"
                style={{
                  animation: 'fade-in 0.45s ease both',
                  animationDelay: `${i * 0.18}s`,
                }}
              >
                <span className="think-kicker">✦ 推理 {i + 1}</span>
                {t}
              </div>
            ))}
          </div>
        </Card>
      )}

      {/* 题材卡网格 */}
      {themes.length > 0 && (
        <div className="grid grid-3" style={{ marginBottom: 16 }}>
          {themes.map((th: NewsTheme) => (
            <Card key={th.theme} pad style={{ display: 'flex', flexDirection: 'column' }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 6 }}>
                <span style={{ fontSize: font.h3, fontWeight: 600, letterSpacing: '-0.01em' }}>{th.theme}</span>
                <Badge tone={trendTone(th.trend)}>{th.trend}</Badge>
              </div>
              <div className="metric-row" style={{ marginTop: 0, marginBottom: 8 }}>
                <span className="metric-chip">
                  <span className="mk">电报</span>
                  <span className="mv">{th.total_news.toLocaleString()}</span>
                </span>
                <span className="metric-chip">
                  <span className="mk">均情绪</span>
                  <span className="mv" style={{ color: polarityColor(th.avg_sentiment) }}>
                    {fmtSigned(th.avg_sentiment, 2)}
                  </span>
                </span>
              </div>
              <ReactECharts option={sparkOption(th)} style={{ height: 84, marginTop: 'auto' }} />
            </Card>
          ))}
        </div>
      )}

      {/* 整体情绪时间线 */}
      <Card title="整体情绪时间线" hint="柱为每日电报数（右轴），蓝线为净情绪（左轴）" pad style={{ marginBottom: 16 }}>
        {timeline.length > 0 ? (
          <ReactECharts option={timelineOption()} style={{ height: 248 }} />
        ) : (
          <Empty msg="该运行无情绪时间线数据" />
        )}
      </Card>

      {/* 头条列表（前 10 条） */}
      <Card title="高阅读头条" hint="按阅读量排序" pad style={{ marginBottom: 16 }}>
        {headlines.length > 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            {headlines.map((h: NewsHeadline, i: number) => (
              <div
                key={i}
                style={{
                  display: 'flex',
                  alignItems: 'baseline',
                  gap: 10,
                  padding: '8px 0',
                  borderBottom: i < headlines.length - 1 ? `0.5px solid ${color.border}` : 'none',
                }}
              >
                <span style={{ fontSize: 11.5, color: color.textFaint, fontFamily: font.mono, whiteSpace: 'nowrap' }}>
                  {h.date} {h.time}
                </span>
                <span style={{ fontSize: 13, color: color.text, flex: 1, lineHeight: 1.5 }}>
                  {cleanTitle(h.title)}
                  {h.title_llm && (
                    <span title="原始缺标题，由小模型据正文生成"
                          style={{ fontSize: 10, color: color.accent, marginLeft: 6, fontWeight: 600, whiteSpace: 'nowrap' }}>
                      ✦ AI 拟题
                    </span>
                  )}
                </span>
                <Badge tone={h.polarity > 0 ? 'good' : h.polarity < 0 ? 'bad' : 'neutral'}>
                  {polarityLabel(h.polarity)}
                </Badge>
                {h.reads != null && (
                  <span style={{ fontSize: 11.5, color: color.textFaint, fontFamily: font.mono, whiteSpace: 'nowrap' }}>
                    {h.reads.toLocaleString()} 阅
                  </span>
                )}
              </div>
            ))}
          </div>
        ) : (
          <Empty msg="该运行无头条数据" />
        )}
      </Card>

      {/* 底部：summary + note */}
      {data.summary && (
        <div style={{ fontSize: 13.5, color: color.textMuted, lineHeight: 1.7, letterSpacing: '-0.005em', marginBottom: 8 }}>
          {data.summary}
        </div>
      )}
      {data.note && (
        <div style={{ fontSize: 11.5, color: color.textFaint, lineHeight: 1.6, letterSpacing: '-0.005em' }}>
          {data.note}
        </div>
      )}
    </div>
  );
};

export default NewsThinking;
