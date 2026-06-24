// 迭代 reward 曲线（Round 13 抽取共享）：每轮"本轮最优净Sharpe + 最优至今(前沿) + 归档前沿规模"，
// 数据来自 factor_combo.rounds（GRPO 与 MCTS 同口径，rounds_log 都记 best_net_sharpe/archive_front_size）。
// revealed 控制揭示到第几轮（与逐轮动画同步）。GRPO 与 MCTS 两个动画复用同一曲线，避免口径漂移。
import React, { useMemo } from 'react';
import ReactECharts from 'echarts-for-react';
import type { ComboRound } from '../types';
import { color, font } from '../theme';
import { tooltipStyle } from '../chart';

const RewardCurve: React.FC<{ rounds: ComboRound[]; revealed?: number; height?: number }> = ({ rounds, revealed, height = 200 }) => {
  // 仅在 rounds/revealed 变化时重建 ECharts option（避免父组件无关重渲染时整图重算）。
  const option = useMemo(() => {
  const shown = revealed != null ? rounds.slice(0, Math.max(1, revealed)) : rounds;
  const bestPerRound = shown.map((r) => r.best_net_sharpe ?? null);
  let run = -Infinity;
  const bestSoFar = bestPerRound.map((v) => { if (v != null && v > run) run = v; return run === -Infinity ? null : run; });
  const frontSize = shown.map((r) => r.archive_front_size ?? null);

  return {
    backgroundColor: 'transparent', textStyle: { fontFamily: font.sans },
    tooltip: { trigger: 'axis' as const, ...tooltipStyle },
    legend: { data: ['最优至今(前沿)', '本轮最优', '归档前沿规模'], top: 0, textStyle: { color: color.textMuted, fontSize: 11 }, itemWidth: 12, itemHeight: 8 },
    grid: { top: 30, bottom: 26, left: 44, right: 40, containLabel: true },
    xAxis: {
      type: 'category' as const, data: shown.map((r) => `第${r.round}轮`),
      axisLabel: { color: color.textMuted, fontSize: 10, hideOverlap: true }, axisLine: { lineStyle: { color: color.border } }, axisTick: { show: false },
    },
    yAxis: [
      { type: 'value' as const, name: 'reward(净Sharpe)', nameTextStyle: { color: color.textFaint, fontSize: 10 },
        axisLabel: { color: color.textMuted, fontSize: 10, fontFamily: font.mono }, axisLine: { show: false },
        splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } } },
      { type: 'value' as const, name: '前沿数', nameTextStyle: { color: color.textFaint, fontSize: 10 }, min: 0,
        axisLabel: { color: color.textFaint, fontSize: 10, fontFamily: font.mono }, axisLine: { show: false }, splitLine: { show: false } },
    ],
    series: [
      { name: '归档前沿规模', type: 'bar' as const, yAxisIndex: 1, data: frontSize, barMaxWidth: 16, itemStyle: { color: color.accent, opacity: 0.5, borderRadius: [3, 3, 0, 0] }, z: 1 },
      { name: '本轮最优', type: 'line' as const, data: bestPerRound, smooth: true, showSymbol: false, lineStyle: { color: color.textFaint, width: 1.5, type: 'dashed' as const }, z: 2 },
      { name: '最优至今(前沿)', type: 'line' as const, data: bestSoFar, smooth: true, showSymbol: true, symbolSize: 5,
        lineStyle: { color: color.good, width: 2.6 }, itemStyle: { color: color.good }, areaStyle: { color: color.goodSoft, opacity: 0.35 }, z: 3 },
    ],
  };
  }, [rounds, revealed]);
  return <ReactECharts option={option} style={{ height }} notMerge />;
};

export default React.memo(RewardCurve);
