import React, { useEffect, useMemo, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getFactorCombo } from '../../api';
import type { FactorCombo as FactorComboData, ComboCandidate, ComboRound, ComboSearcherDetail } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, MiniStat, Segmented } from '../../components/ui';
import { color, font, fmt, fmtSigned } from '../../theme';
import { tooltipStyle } from '../../chart';
import GrpoFlow from './GrpoFlow';
import MctsTree from '../../components/MctsTree';

// 多目标键 → 展示（neg_* 还原为正向回撤/换手）
function maxDD(c: ComboCandidate): number | null {
  const m = c.metrics?.max_drawdown;
  return m == null ? null : m;
}

// 散点共用坐标轴（净 OOS IC × 净 Sharpe）。
const scatterAxis = {
  xAxis: {
    type: 'value' as const, name: '净 OOS IC', nameLocation: 'middle' as const, nameGap: 26,
    nameTextStyle: { color: color.textFaint, fontSize: 11 },
    axisLabel: { color: color.textMuted, fontSize: 10, fontFamily: font.mono },
    axisLine: { show: false }, splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } },
  },
  yAxis: {
    type: 'value' as const, name: '净 Sharpe',
    nameTextStyle: { color: color.textFaint, fontSize: 11 },
    axisLabel: { color: color.textMuted, fontSize: 10, fontFamily: font.mono },
    axisLine: { show: false }, splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } },
  },
};

function candTip(c: ComboCandidate, value: number[]): string {
  return `<b>${c.factors.join(' + ')}</b><br/>净OOS IC ${fmt(c.objectives.net_oos_ic ?? value[0], 4)} · 净Sharpe ${fmt(c.objectives.net_sharpe ?? value[1], 2)}`
    + `<br/>NW |t| ${fmt(c.objectives.nw_t, 2)} · 最大回撤 ${fmt(maxDD(c), 4)} · 换手 ${fmt(c.metrics?.turnover, 2)}`
    + `<br/>优势 ${fmtSigned(c.advantage, 2)} · 封闭 IC ${fmt(c.sealed_ic, 4)}`;
}

// ───────────────────────── 单搜索器明细（GRPO 或 MCTS 通用）─────────────────────────
// 渲染：最优组合 + 关键指标 + 显著性 + Pareto 散点 + 前沿表 + 迭代动画（MctsTree / GrpoFlow）。
const SearcherView: React.FC<{ combo: FactorComboData; mode: 'grpo' | 'grpo_mcts' }> = ({ combo, mode }) => {
  const front = combo.pareto_front ?? [];
  const rounds = combo.rounds ?? [];
  const top = front[0];

  const scatterOption = useMemo(() => {
    const bgPts = rounds.flatMap((r) =>
      (r.candidates ?? [])
        .filter((c) => c.net_oos_ic != null && c.net_sharpe != null)
        .map((c) => [c.net_oos_ic, c.net_sharpe]));
    const frontPts = front
      .filter((c) => c.objectives.net_oos_ic != null && c.objectives.net_sharpe != null)
      .map((c) => ({ value: [c.objectives.net_oos_ic, c.objectives.net_sharpe], cand: c }));
    return {
      backgroundColor: 'transparent',
      textStyle: { fontFamily: font.sans },
      tooltip: {
        ...tooltipStyle, trigger: 'item' as const,
        formatter: (p: { data: { cand?: ComboCandidate }; value: number[] }) => {
          const c = p.data?.cand;
          return c ? candTip(c, p.value) : `净OOS IC ${fmt(p.value[0], 4)} · 净Sharpe ${fmt(p.value[1], 2)}`;
        },
      },
      legend: { data: ['候选', 'Pareto 前沿'], top: 0, textStyle: { color: color.textMuted, fontSize: 11 }, itemWidth: 12, itemHeight: 8 },
      grid: { top: 30, bottom: 44, left: 56, right: 24, containLabel: true },
      ...scatterAxis,
      series: [
        { name: '候选', type: 'scatter' as const, data: bgPts, symbolSize: 6, itemStyle: { color: color.textFaint, opacity: 0.28 }, z: 1 },
        {
          name: 'Pareto 前沿', type: 'scatter' as const, data: frontPts, symbolSize: 13, z: 3,
          itemStyle: { color: color.good, borderColor: '#fff', borderWidth: 1 }, emphasis: { scale: 1.4 },
        },
      ],
    };
  }, [front, rounds]);

  if (!top) return <Empty msg="该搜索器无前沿组合数据" />;

  return (
    <>
      {/* 该搜索器概览（含本次实际使用的搜索参数） */}
      <div style={{ fontSize: 12, color: color.textFaint, margin: '2px 2px 12px', lineHeight: 1.6 }}>
        {combo.pool_size != null && <>因子池 <span className="mono" style={{ color: color.textMuted }}>{combo.pool_size}</span> · </>}
        共 <span className="mono" style={{ color: color.textMuted }}>{combo.n_candidates_total ?? '—'}</span> 候选 / {rounds.length} 轮 ·
        Pareto 前沿 <span className="mono" style={{ color: color.good }}>{front.length}</span> 个组合
        {combo.config?.used_llm ? ' · LLM 调度' : ' · 离线确定性'}
        {mode === 'grpo_mcts'
          ? <>{combo.config?.mcts_c_puct != null && <> · c_puct <span className="mono" style={{ color: color.textMuted }}>{combo.config.mcts_c_puct}</span></>}
              {combo.config?.mcts_max_combo != null && <> · 最大 <span className="mono" style={{ color: color.textMuted }}>{combo.config.mcts_max_combo}</span> 因子</>}</>
          : <>{combo.config?.n_lenses != null && <> · <span className="mono" style={{ color: color.textMuted }}>{combo.config.n_lenses}</span> 视角 × <span className="mono" style={{ color: color.textMuted }}>{combo.config.per_lens}</span> 提案</>}</>}
      </div>

      {/* 最优组合 */}
      <div className="card card-pad" style={{ marginBottom: 12, background: color.surface2 }}>
        <div style={{ fontSize: 12, color: color.textMuted, marginBottom: 6 }}>
          最优组合（按净 Sharpe） · 组合方式 <span className="mono" style={{ color: color.accent }}>{top.op || 'linear'}</span>
        </div>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          {top.factors.map((f) => {
            const sg = top.signs?.[f]; const cf = top.coeffs?.[f];
            return (
              <span key={f} className="mono" style={{ fontSize: 13, color: color.text, background: color.surface, border: `0.5px solid ${color.border}`, borderRadius: 7, padding: '3px 9px' }}>
                {sg != null && sg < 0 ? <span style={{ color: color.bad }}>−</span> : null}{f}
                {cf != null && cf !== 1 ? <span style={{ color: color.accent, marginLeft: 3 }}>×{cf}</span> : null}
              </span>
            );
          })}
        </div>
      </div>
      <div className="grid grid-3" style={{ marginBottom: 16 }}>
        <MiniStat label="净 Sharpe" value={fmt(top.objectives.net_sharpe, 2)} tone={(top.objectives.net_sharpe ?? 0) >= 0 ? 'good' : 'bad'} />
        <MiniStat label="净 OOS IC" value={fmt(top.objectives.net_oos_ic, 4)} />
        <MiniStat label="封闭段 IC" value={fmt(top.sealed_ic, 4)} tone={(top.sealed_ic ?? 0) >= 0 ? 'good' : 'bad'} />
      </div>

      {/* 组合回归显著性 */}
      {top.significance && (
        <div className="card card-pad" style={{ marginBottom: 16, borderLeft: `3px solid ${top.significance.level === 'good' ? color.good : top.significance.level === 'bad' ? color.bad : color.warn}` }}>
          <div style={{ fontSize: 13, fontWeight: 600, color: top.significance.level === 'good' ? color.good : top.significance.level === 'bad' ? color.bad : color.warn, marginBottom: 8 }}>
            最优组合回归显著性 · {top.significance.verdict}
          </div>
          <div className="grid grid-3">
            <MiniStat label="RankIC NW t" value={fmt(top.significance.rank_ic_nw?.t_nw, 2)} tone={Math.abs(top.significance.rank_ic_nw?.t_nw ?? 0) >= 1.96 ? 'good' : 'default'} />
            <MiniStat label="Fama-MacBeth NW t" value={fmt(top.significance.fama_macbeth?.t_nw, 2)} tone={Math.abs(top.significance.fama_macbeth?.t_nw ?? 0) >= 1.96 ? 'good' : 'default'} />
            <MiniStat label="FM 平均斜率 β" value={fmt(top.significance.fama_macbeth?.mean_beta, 5)} />
          </div>
          <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 8, lineHeight: 1.6 }}>
            组合与单因子同口径：RankIC 经 Newey-West 自相关校正、Fama-MacBeth 逐日截面回归;|t|≥1.96 约 5% 显著。
          </div>
        </div>
      )}

      {/* Pareto 前沿散点 */}
      <Card title="多目标 Pareto 前沿" hint="横轴净 OOS IC · 纵轴净 Sharpe · 绿点为非支配前沿" pad style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 8, lineHeight: 1.6 }}>
          每个点是一个多因子组合；灰点为历轮候选，绿点为最终 Pareto 前沿（在净OOS IC / 净Sharpe / 显著性 / −回撤 / −换手 五目标上互不支配）。
          没有"唯一最优"，前沿给出可投资性的取舍面。
        </div>
        <ReactECharts option={scatterOption} style={{ height: 280 }} />
      </Card>

      {/* Pareto 前沿表 */}
      <Card title="Pareto 前沿组合" hint={`${front.length} 个 · 按净Sharpe 排序`} pad={false} style={{ marginBottom: 16 }}>
        <div style={{ overflowX: 'auto' }}>
          <table className="data-table dense sticky-first" style={{ width: '100%', fontSize: 12.5 }}>
            <thead>
              <tr style={{ color: color.textMuted, textAlign: 'right' }}>
                <th style={{ textAlign: 'left' }}>组合</th>
                <th>净OOS IC</th><th>净Sharpe</th><th>NW t</th><th>FM t</th><th style={{ textAlign: 'center' }}>显著</th><th>最大回撤</th><th>换手</th><th>封闭IC</th><th style={{ textAlign: 'center' }}>critic</th>
              </tr>
            </thead>
            <tbody>
              {front.map((c, i) => {
                const sigT = c.significance?.rank_ic_nw?.t_nw;
                const fmT = c.significance?.fama_macbeth?.t_nw;
                const sigMark = c.sig_level === 'good' ? <span style={{ color: color.good }}>✓✓</span>
                  : c.sig_level === 'warn' ? <span style={{ color: color.warn }}>✓</span>
                  : c.significance ? <span style={{ color: color.bad }}>✕</span> : <span style={{ color: color.textFaint }}>—</span>;
                return (
                <tr key={c.id} style={{ textAlign: 'right', background: c.significant ? color.goodSoft : 'transparent' }}>
                  <td style={{ textAlign: 'left', maxWidth: 260, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                      title={c.factors.join(' + ')}>
                    <span className="mono" style={{ color: color.text, fontWeight: i === 0 ? 700 : 500 }}>{c.factors.join(' + ')}</span>
                    {c.op && c.op !== 'linear' && <span style={{ marginLeft: 5, fontSize: 10, color: color.accent }}>{c.op}</span>}
                  </td>
                  <td className="mono" style={{ color: color.textMuted }}>{fmt(c.objectives.net_oos_ic, 4)}</td>
                  <td className="mono" style={{ color: (c.objectives.net_sharpe ?? 0) >= 0 ? color.good : color.bad, fontWeight: 600 }}>{fmt(c.objectives.net_sharpe, 2)}</td>
                  <td className="mono" style={{ color: Math.abs(sigT ?? 0) >= 1.96 ? color.good : color.textMuted }}>{fmt(sigT, 2)}</td>
                  <td className="mono" style={{ color: Math.abs(fmT ?? 0) >= 1.96 ? color.good : color.textMuted }}>{fmt(fmT, 2)}</td>
                  <td style={{ textAlign: 'center' }}>{sigMark}</td>
                  <td className="mono" style={{ color: color.textMuted }}>{fmt(maxDD(c), 4)}</td>
                  <td className="mono" style={{ color: color.textMuted }}>{fmt(c.metrics?.turnover, 2)}</td>
                  <td className="mono" style={{ color: (c.sealed_ic ?? 0) >= 0 ? color.good : color.bad }}>{fmt(c.sealed_ic, 4)}</td>
                  <td style={{ textAlign: 'center' }}>{c.critique?.survives ? <span style={{ color: color.good }}>✓</span> : <span style={{ color: color.bad }}>✕</span>}</td>
                </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', padding: '8px 14px 12px', fontSize: 11, color: color.textMuted }}>
          <span><b style={{ color: color.good }}>✓✓</b> 强显著</span>
          <span><b style={{ color: color.warn }}>✓</b> 边际显著</span>
          <span><b style={{ color: color.bad }}>✕</b> 不显著</span>
          <span style={{ color: color.textFaint }}>显著=NW HAC / Fama-MacBeth t；critic=对抗反驳存活</span>
        </div>
      </Card>

      {/* 迭代动画：MCTS 走探索因子链前缀树，GRPO 走逐轮派发动画 */}
      {rounds.length > 0 && (mode === 'grpo_mcts' ? <MctsTree combo={combo} /> : <GrpoFlow rounds={rounds} front={front} />)}
    </>
  );
};

// ───────────────────────── 对比页（both 模式）：两搜索前沿并列散点 + 对比表 ─────────────────────────
const CompareTab: React.FC<{ data: FactorComboData; comboG: FactorComboData; comboM: FactorComboData }> = ({ data, comboG, comboM }) => {
  const winner = data.comparison?.winner;
  const overlay = useMemo(() => {
    const pts = (front: ComboCandidate[], name: string, c: string) => ({
      name, type: 'scatter' as const, symbolSize: 12, z: name === 'MCTS 前沿' ? 3 : 2,
      itemStyle: { color: c, borderColor: '#fff', borderWidth: 1 }, emphasis: { scale: 1.4 },
      data: front.filter((x) => x.objectives.net_oos_ic != null && x.objectives.net_sharpe != null)
        .map((x) => ({ value: [x.objectives.net_oos_ic, x.objectives.net_sharpe], cand: x })),
    });
    return {
      backgroundColor: 'transparent', textStyle: { fontFamily: font.sans },
      tooltip: {
        ...tooltipStyle, trigger: 'item' as const,
        formatter: (p: { seriesName: string; data: { cand?: ComboCandidate }; value: number[] }) => {
          const c = p.data?.cand;
          return c ? `<b>[${p.seriesName.replace(' 前沿', '')}]</b> ${candTip(c, p.value)}` : '';
        },
      },
      legend: { data: ['GRPO 前沿', 'MCTS 前沿'], top: 0, textStyle: { color: color.textMuted, fontSize: 11 }, itemWidth: 12, itemHeight: 8 },
      grid: { top: 30, bottom: 44, left: 56, right: 24, containLabel: true },
      ...scatterAxis,
      series: [pts(comboG.pareto_front ?? [], 'GRPO 前沿', color.accent), pts(comboM.pareto_front ?? [], 'MCTS 前沿', color.warn)],
    };
  }, [comboG, comboM]);

  return (
    <>
      <Card title="搜索策略对比 · GRPO 群体 vs MCTS 树搜索" hint={`胜者：${winner === 'grpo_mcts' ? 'MCTS' : 'GRPO'}`} pad style={{ marginBottom: 16 }}>
        <div style={{ overflowX: 'auto' }}>
          <table className="data-table dense sticky-first" style={{ width: '100%', fontSize: 12.5 }}>
            <thead><tr style={{ color: color.textMuted, textAlign: 'right' }}><th style={{ textAlign: 'left' }}>策略</th><th>前沿数</th><th>最优净Sharpe</th><th>轮数</th><th>候选数</th></tr></thead>
            <tbody>
              {(['grpo', 'grpo_mcts'] as const).map((k) => {
                const s = data.comparison?.[k] as ComboSearcherDetail | undefined; if (!s) return null;
                const win = winner === k;
                return (
                  <tr key={k} style={{ textAlign: 'right', background: win ? color.goodSoft : 'transparent' }}>
                    <td style={{ textAlign: 'left', fontWeight: win ? 700 : 500 }}>{k === 'grpo_mcts' ? 'MCTS 树搜索' : 'GRPO 群体采样'}{win ? ' ★' : ''}</td>
                    <td className="mono">{s.front_size}</td>
                    <td className="mono" style={{ color: (s.best_net_sharpe ?? 0) >= 0 ? color.good : color.bad }}>{fmt(s.best_net_sharpe, 2)}</td>
                    <td className="mono" style={{ color: color.textMuted }}>{s.rounds_run}</td>
                    <td className="mono" style={{ color: color.textMuted }}>{s.n_candidates}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 8, lineHeight: 1.6 }}>
          同预算下并列跑两种搜索，取把前沿推得更高者为主产物（胜者下方标 ★）；两者各自找到的组合都保留在对应分页与下方交易动画、A/B 实验中。
        </div>
      </Card>

      <Card title="两搜索前沿并列" hint="蓝＝GRPO · 橙＝MCTS · 越靠右上越优" pad style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 8, lineHeight: 1.6 }}>
          同一净OOS IC × 净Sharpe 平面上叠放两种搜索的 Pareto 前沿，直观看哪种搜索把可投资取舍面推得更远。各搜索的完整候选/迭代见对应分页。
        </div>
        <ReactECharts option={overlay} style={{ height: 300 }} />
      </Card>
    </>
  );
};

// 把 both 模式某一搜索器的明细收敛成一个 FactorCombo 形状的对象（供 SearcherView/动画统一消费）。
// 旧 run 的 comparison 可能仅含摘要（无 pareto_front/rounds）：胜者退回顶层主产物，败者则为空（分页给出提示）。
function scopeCombo(data: FactorComboData, det: ComboSearcherDetail | undefined, isWinner: boolean): FactorComboData {
  const pf = det?.pareto_front?.length ? det.pareto_front : (isWinner ? data.pareto_front : []);
  const rounds = det?.rounds?.length ? det.rounds : (isWinner ? data.rounds : []);
  return {
    ...data, comparison: undefined,
    pareto_front: pf, rounds,
    config: det?.config ?? data.config,
    pool_size: det?.pool_size ?? (isWinner ? data.pool_size : undefined),
    n_candidates_total: det?.n_candidates_total ?? (isWinner ? data.n_candidates_total : undefined),
  };
}

type Tab = 'cmp' | 'grpo' | 'mcts';

const FactorCombo: React.FC<{ runId: string; data?: FactorComboData | null }> = ({ runId, data: inlineData }) => {
  const [fetched, setFetched] = useState<FactorComboData | null>(null);
  const [loading, setLoading] = useState(!inlineData);
  const [tab, setTab] = useState<Tab>('cmp');

  useEffect(() => {
    if (inlineData || !runId) { setLoading(false); return; }
    setLoading(true);
    getFactorCombo(runId).then((d) => {
      setFetched(d && !d.error ? d : null);
      setLoading(false);
    });
  }, [runId, inlineData]);

  const data = inlineData && !inlineData.error ? inlineData : fetched;

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (!data) return <div className="artifact-pane"><Empty msg="该运行无组合构建数据" /></div>;
  if (!data.pareto_front?.length) {
    const dg = data.diagnostic;
    return (
      <div className="artifact-pane">
        <div className="card card-pad" style={{ borderLeft: `3px solid ${color.warn}` }}>
          <div style={{ fontSize: 15, fontWeight: 600, color: color.warn, marginBottom: 8 }}>组合搜索未产出有效前沿</div>
          {dg ? (
            <>
              <div style={{ fontSize: 13, color: color.textMuted, lineHeight: 1.7 }}>{dg.reason}</div>
              <div className="grid grid-3" style={{ marginTop: 12 }}>
                <MiniStat label="评估候选" value={String(dg.n_candidates_evaluated)} />
                <MiniStat label="通过有效性" value={`${dg.n_valid}`} tone={dg.n_valid > 0 ? 'good' : 'bad'} />
                <MiniStat label="研究段/样本外(交易日)" value={`${dg.train_days} / ${dg.val_days}+${dg.sealed_days}`} tone={dg.train_days >= dg.min_required_days ? 'good' : 'bad'} />
              </div>
              <div style={{ fontSize: 11.5, color: color.textFaint, marginTop: 10, lineHeight: 1.6 }}>
                这是有效性门控在数据过短时的正确行为（拒绝在不可信样本上给出组合），并非搜索故障，也未放宽门控。单因子排名不受此影响，可在「单因子/因子库」查看。
              </div>
            </>
          ) : (
            <div style={{ fontSize: 13, color: color.textMuted, lineHeight: 1.7 }}>该运行无组合构建数据（可能是更早版本的运行；请用新引擎重跑）。</div>
          )}
        </div>
      </div>
    );
  }

  const rounds = data.rounds ?? [];
  const sm = data.config?.search_mode;
  const winner = data.comparison?.winner;
  const isBoth = !!(data.comparison?.grpo && data.comparison?.grpo_mcts);
  const showMcts = isBoth ? winner === 'grpo_mcts' : sm === 'grpo_mcts';
  const modeTitle = isBoth ? '组合构建 · GRPO×MCTS 对比' : showMcts ? '组合构建 · MCTS 树搜索' : '组合构建 · GRPO 群体搜索';
  const modeDesc = isBoth
    ? '同预算下并列运行 GRPO 群体搜索与 MCTS 树搜索；两者各自的前沿、迭代过程与有意义因子均保留，可在下方分页切换查看，对比页直观看哪种搜索更优。'
    : showMcts
    ? '单搜索器 PUCT 树搜索：沿最优前缀深入加因子 → 评估混合价值（超体积/净Sharpe/非支配）→ 回传更新先验 → 下一轮深入。'
    : '多视角 proposer 并行找多因子组合 → 各自回测/显著性多目标打分 → NSGA-II 非支配排序 + 组内相对优势 → 反思器总结规律喂回下一轮。';

  const comboG = isBoth ? scopeCombo(data, data.comparison?.grpo, winner === 'grpo') : data;
  const comboM = isBoth ? scopeCombo(data, data.comparison?.grpo_mcts, winner === 'grpo_mcts') : data;
  const tabs: { key: Tab; label: string }[] = [
    { key: 'cmp', label: '对比' },
    { key: 'grpo', label: `GRPO 群体搜索${winner === 'grpo' ? ' ★' : ''}` },
    { key: 'mcts', label: `MCTS 树搜索${winner === 'grpo_mcts' ? ' ★' : ''}` },
  ];

  return (
    <div className="artifact-pane">
      {/* 结论横幅 */}
      <div className="card" style={{ padding: '18px 22px', marginBottom: 16, background: color.goodSoft, borderLeft: `3px solid ${color.good}`, borderTopLeftRadius: 16, borderBottomLeftRadius: 16 }}>
        <div style={{ fontSize: 20, fontWeight: 600, color: color.good, letterSpacing: '-0.01em' }}>{modeTitle}</div>
        <div style={{ marginTop: 6, fontSize: 13, color: color.textMuted, lineHeight: 1.6 }}>
          {modeDesc}
          {!isBoth && (
            <>
              <br />
              因子池 <span className="mono" style={{ color: color.text }}>{data.pool_size}</span>
              {' '}· 共 <span className="mono" style={{ color: color.text }}>{data.n_candidates_total}</span> 候选 / {rounds.length} 轮
              {' '}· Pareto 前沿 <span className="mono" style={{ color: color.good }}>{data.pareto_front.length}</span> 个组合
              {data.config?.used_llm ? ' · LLM 调度' : ' · 离线确定性'}
            </>
          )}
        </div>
      </div>

      {isBoth ? (
        <>
          <div style={{ marginBottom: 16 }}>
            <Segmented<Tab> options={tabs} value={tab} onChange={setTab} />
          </div>
          {tab === 'cmp' && <CompareTab data={data} comboG={comboG} comboM={comboM} />}
          {tab === 'grpo' && (comboG.pareto_front?.length
            ? <SearcherView combo={comboG} mode="grpo" />
            : <Empty msg="该运行未保存 GRPO 搜索的完整明细，请重新运行以查看（仅胜者明细在更早版本中持久化）。" />)}
          {tab === 'mcts' && (comboM.pareto_front?.length
            ? <SearcherView combo={comboM} mode="grpo_mcts" />
            : <Empty msg="该运行未保存 MCTS 搜索的完整明细，请重新运行以查看（仅胜者明细在更早版本中持久化）。" />)}
        </>
      ) : (
        <SearcherView combo={data} mode={showMcts ? 'grpo_mcts' : 'grpo'} />
      )}

      <div style={{ fontSize: 11.5, color: color.textFaint, lineHeight: 1.6, padding: '10px 4px 0' }}>{data.caveat}</div>
    </div>
  );
};

export default FactorCombo;
