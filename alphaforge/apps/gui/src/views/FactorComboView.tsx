// 深入分析 · 组合构建（GRPO）：与全链路流水线里的 factor_combo 产物同源，独立页便于浏览历轮 Pareto 前沿。
import React from 'react';
import { ViewHeader } from '../components/ui';
import FactorCombo from './artifacts/FactorCombo';

const FactorComboView: React.FC<{ runId: string }> = ({ runId }) => (
  <div className="view">
    <ViewHeader title="组合构建（GRPO）" subtitle="多视角并行找多因子组合 → 多目标 Pareto → 反思 loop；与主流水线「组合构建」步同源" />
    <FactorCombo runId={runId} />
  </div>
);

export default FactorComboView;
