// 全链路阶段顺序（用于进度条；单调取最大位置）。AgentRun 与运行管理面板共用，避免两处分叉。
export const PHASE_ORDER = [
  '启动', '数据新鲜度', '数据底座', '舆情上下文', '因子矩阵', '单因子评估', '治理门控', '回归显著性',
  '交易明细', '组合构建', '市场状态', 'Alpha/Beta 归因', '可投资性评分卡', '搜寻 Agent', '因子发现', '组合构建·GRPO', '候选对比', '实验', '尽调报告', '完成',
];

// 运行类型 -> 中文标签（缺省=全链路 pipeline）
export const KIND_LABEL: Record<string, string> = {
  react: '研究',
  swarm: '群体',
  'react-continue': '续跑',
  pipeline: '全链路',
};

export function kindLabel(kind?: string): string {
  return KIND_LABEL[kind || 'pipeline'] || '全链路';
}

// 运行状态 -> 展示文案与色调（与 ui.Badge tone 对齐）
export const STATUS_META: Record<string, { label: string; tone: 'good' | 'warn' | 'bad' | 'accent' | 'neutral' }> = {
  running: { label: '运行中', tone: 'accent' },
  queued: { label: '排队中', tone: 'neutral' },
  done: { label: '已完成', tone: 'good' },
  error: { label: '失败', tone: 'bad' },
  cancelled: { label: '已取消', tone: 'warn' },
};
