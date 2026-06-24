import React, { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { getAlphaBeta } from '../../api';
import type { AlphaBeta as AlphaBetaData, RegimeFragilityOne } from '../../types';
import LoadingSpinner from '../../components/LoadingSpinner';
import { Card, Empty, MiniStat, Callout, Badge } from '../../components/ui';
import { color, font, fmt, fmtSigned } from '../../theme';
import { tooltipStyle } from '../../chart';

const bannerColor: Record<string, string> = { good: color.good, warn: color.warn, bad: color.bad, info: color.accent };
const bannerSoft: Record<string, string> = { good: color.goodSoft, warn: color.warnSoft, bad: color.badSoft, info: color.accentSoft };

function pct(x: number | null | undefined): string {
  return x == null || Number.isNaN(x) ? '—' : (x * 100).toFixed(1) + '%';
}

// 人民币金额格式化：亿 / 万。
function fmtAUM(x: number | null | undefined): string {
  if (x == null || Number.isNaN(x)) return '—';
  if (x >= 1e8) return (x / 1e8).toFixed(x >= 1e9 ? 0 : 1) + ' 亿';
  if (x >= 1e4) return (x / 1e4).toFixed(0) + ' 万';
  return String(Math.round(x));
}

const AlphaBeta: React.FC<{ runId: string }> = ({ runId }) => {
  const [data, setData] = useState<AlphaBetaData | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getAlphaBeta(runId).then((d) => {
      setData(d && !d.error ? d : null);
      setLoading(false);
    });
  }, [runId]);

  if (loading) return <div className="artifact-pane"><LoadingSpinner /></div>;
  if (!data) return <div className="artifact-pane"><Empty msg="该运行无 Alpha/Beta 归因数据" /></div>;

  const pa = data.portfolio_attribution;
  const accent = bannerColor[data.level] ?? color.textMuted;
  const accentSoft = bannerSoft[data.level] ?? color.surface2;

  // ---- 收益方差分解条：市场 beta 解释占比（R²） vs 残差（含 alpha） ----
  const r2 = pa.beta_explained_var_ratio;
  const betaShare = r2 == null ? null : Math.max(0, Math.min(1, r2));
  const residShare = betaShare == null ? null : 1 - betaShare;

  // ---- IC 对比：style 中性化 |IC| vs style+beta 中性化 |IC| ----
  const icc = data.ic_collapse;
  const icBars = icc.available
    ? [
        { name: 'style 中性化', value: icc.ic_style_neutralized == null ? null : Math.abs(icc.ic_style_neutralized) },
        { name: 'style + beta 中性化', value: icc.ic_style_plus_beta_neutralized == null ? null : Math.abs(icc.ic_style_plus_beta_neutralized) },
      ]
    : [];
  const icMax = Math.max(0.001, ...icBars.map((b) => b.value ?? 0)) * 1.15;
  const icOption = {
    backgroundColor: 'transparent',
    textStyle: { fontFamily: font.sans },
    tooltip: { trigger: 'axis' as const, axisPointer: { type: 'shadow' as const }, ...tooltipStyle },
    grid: { top: 12, bottom: 22, left: 132, right: 56, containLabel: true },
    xAxis: {
      type: 'value' as const, min: 0, max: icMax,
      axisLabel: { color: color.textFaint, fontSize: 10, fontFamily: font.mono },
      axisLine: { show: false },
      splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } },
    },
    yAxis: {
      type: 'category' as const, data: icBars.map((b) => b.name),
      axisLabel: { color: color.textMuted, fontSize: 11.5, fontFamily: font.sans },
      axisLine: { lineStyle: { color: color.border } }, axisTick: { show: false },
    },
    series: [{
      type: 'bar' as const, barMaxWidth: 18,
      data: icBars.map((b, i) => ({ value: b.value, itemStyle: { color: i === 0 ? color.accent : color.warn, borderRadius: [0, 5, 5, 0] } })),
      label: { show: true, position: 'right' as const, color: color.textMuted, fontSize: 11, fontFamily: font.mono, formatter: (p: { value: number | null }) => fmt(p.value, 4) },
    }],
  };

  // ---- 样本外 IC 衰减折线 ----
  const decay = data.decay;
  const insufficientDecay = decay.reason === 'insufficient_folds';
  const decayOption = {
    backgroundColor: 'transparent',
    textStyle: { fontFamily: font.sans },
    tooltip: { trigger: 'axis' as const, ...tooltipStyle, formatter: (ps: { dataIndex: number }[]) => `第 ${(ps[0]?.dataIndex ?? 0) + 1} 折<br/>样本外 IC：${fmtSigned(decay.oos_ic_series[ps[0]?.dataIndex ?? 0], 5)}` },
    grid: { top: 18, bottom: 28, left: 52, right: 20, containLabel: true },
    xAxis: {
      type: 'category' as const, data: decay.oos_ic_series.map((_, i) => `折${i + 1}`),
      axisLabel: { color: color.textFaint, fontSize: 10, fontFamily: font.mono },
      axisLine: { lineStyle: { color: color.border } }, axisTick: { show: false },
    },
    yAxis: {
      type: 'value' as const,
      axisLabel: { color: color.textMuted, fontSize: 10, fontFamily: font.mono },
      axisLine: { show: false },
      splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } },
    },
    series: [{
      type: 'line' as const, data: decay.oos_ic_series, smooth: false, showSymbol: true, symbolSize: 7,
      lineStyle: { color: decay.decay_suspected ? color.warn : color.accent, width: 2 },
      itemStyle: { color: decay.decay_suspected ? color.warn : color.accent },
      markLine: { silent: true, symbol: 'none', lineStyle: { color: color.borderStrong, type: 'dashed' as const }, data: [{ yAxis: 0 }], label: { show: false } },
    }],
  };

  // ---- 中性化阶梯：|IC| 在 style → style+beta → style+beta+PCA 三档（PCA 档为压力上界）----
  const sn = data.statistical_neutralization;
  const ladder: { name: string; value: number | null; tone: string }[] = [
    { name: 'style 中性化', value: icc.available && icc.ic_style_neutralized != null ? Math.abs(icc.ic_style_neutralized) : null, tone: color.accent },
    { name: '+ 市场 beta', value: icc.available && icc.ic_style_plus_beta_neutralized != null ? Math.abs(icc.ic_style_plus_beta_neutralized) : null, tone: color.good },
    { name: '+ 统计风险(PCA·上界)', value: sn?.available && sn.ic_full_neutralized != null ? Math.abs(sn.ic_full_neutralized) : null, tone: color.warn },
  ];
  const ladderMax = Math.max(0.001, ...ladder.map((b) => b.value ?? 0)) * 1.15;
  const ladderOption = {
    backgroundColor: 'transparent', textStyle: { fontFamily: font.sans },
    tooltip: { trigger: 'axis' as const, axisPointer: { type: 'shadow' as const }, ...tooltipStyle },
    grid: { top: 12, bottom: 22, left: 150, right: 56, containLabel: true },
    xAxis: { type: 'value' as const, min: 0, max: ladderMax, axisLabel: { color: color.textFaint, fontSize: 10, fontFamily: font.mono }, axisLine: { show: false }, splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } } },
    yAxis: { type: 'category' as const, data: ladder.map((b) => b.name), axisLabel: { color: color.textMuted, fontSize: 11, fontFamily: font.sans }, axisLine: { lineStyle: { color: color.border } }, axisTick: { show: false } },
    series: [{ type: 'bar' as const, barMaxWidth: 16, data: ladder.map((b) => ({ value: b.value, itemStyle: { color: b.tone, borderRadius: [0, 5, 5, 0] } })), label: { show: true, position: 'right' as const, color: color.textMuted, fontSize: 11, fontFamily: font.mono, formatter: (p: { value: number | null }) => fmt(p.value, 4) } }],
  };

  // ---- 容量曲线：净 Sharpe vs AUM（对数轴），每个冲击系数 c 一条 ----
  const cap = data.capacity;
  const capOption = (() => {
    if (!cap?.available || !cap.curves?.length) return null;
    const aums = cap.aum_grid ?? cap.curves[0].points.map((p) => p.aum);
    const palette = [color.accent, color.warn, color.good, color.bad];
    return {
      backgroundColor: 'transparent', textStyle: { fontFamily: font.sans },
      tooltip: { trigger: 'axis' as const, ...tooltipStyle,
        formatter: (ps: { seriesName: string; dataIndex: number; value: number }[]) =>
          `AUM ${fmtAUM(aums[ps[0]?.dataIndex ?? 0])}<br/>` + ps.map((s) => `${s.seriesName}：净Sharpe ${fmt(s.value, 2)}`).join('<br/>') },
      legend: { top: 0, textStyle: { color: color.textMuted, fontSize: 11 }, data: cap.curves.map((cv) => `c=${cv.impact_coef}`) },
      grid: { top: 30, bottom: 40, left: 52, right: 20, containLabel: true },
      xAxis: { type: 'category' as const, data: aums.map((a) => fmtAUM(a)), name: '投入资金 AUM', nameLocation: 'middle' as const, nameGap: 26, nameTextStyle: { color: color.textFaint, fontSize: 11 }, axisLabel: { color: color.textFaint, fontSize: 10, fontFamily: font.mono, rotate: 30 }, axisLine: { lineStyle: { color: color.border } }, axisTick: { show: false } },
      yAxis: { type: 'value' as const, name: '净 Sharpe', nameTextStyle: { color: color.textFaint, fontSize: 11 }, axisLabel: { color: color.textMuted, fontSize: 10, fontFamily: font.mono }, axisLine: { show: false }, splitLine: { lineStyle: { color: color.border, type: 'dashed' as const, width: 0.5 } } },
      series: cap.curves.map((cv, i) => ({ name: `c=${cv.impact_coef}`, type: 'line' as const, smooth: true, showSymbol: true, symbolSize: 5, data: cv.points.map((p) => p.net_sharpe), lineStyle: { color: palette[i % palette.length], width: 2 }, itemStyle: { color: palette[i % palette.length] }, markLine: { silent: true, symbol: 'none', lineStyle: { color: color.borderStrong, type: 'dashed' as const }, data: [{ yAxis: 0 }], label: { show: false } } })),
    };
  })();

  return (
    <div className="artifact-pane">
      <Callout
        what={<>把选中因子的<b>组合净收益</b>对基准指数回归，分解为<b>市场 beta 暴露</b>与<b>残差 alpha</b>。剥离 beta 后仍显著的残差才算真 alpha；若收益主要由 beta 解释、残差 alpha 不显著，则只是对指数加杠杆，并非选股能力。</>}
        read={[
          '组合净 beta 偏离 1 越多，相当于对指数加/减杠杆的程度越大；残差 alpha 的 |t|≥2 才算统计上站得住。',
          'beta 解释方差占比（R²）越高，组合的涨跌越是被大盘整体行情决定。',
          '衰减/市场状态/拥挤为因子自身历史足迹的诊断，不预测谁套利谁、何时失效。',
        ]}
        caveat="beta 仅相对单一指数（DATA_GAP：无真实行业/市值 PIT 成分）；归因在 research 段（封闭段已排除）用净收益拟合。"
      />

      {/* 结论横幅 */}
      <div className="card result-banner" style={{ background: accentSoft, borderLeftColor: accent }}>
        <div className="result-banner-title" style={{ color: accent }}>{data.headline}</div>
        <div style={{ marginTop: 6, fontSize: 13.5, color: color.textMuted, lineHeight: 1.55 }}>{data.verdict}</div>
        <div style={{ marginTop: 8, fontSize: 12.5, color: color.textFaint }}>
          因子 <span className="mono" style={{ color: color.text }}>{data.factor}</span>
          {pa.available && <>{' '}· 段 <span className="mono" style={{ color: color.text }}>{pa.segment}</span>{' '}· n={pa.n_days}</>}
        </div>
      </div>

      {/* Alpha vs Beta 分解 */}
      <Card title="Alpha vs Beta 分解" hint={pa.available ? `Newey-West 校正 · 滞后阶 L=${pa.nw_lag}` : '样本不足'} pad style={{ marginBottom: 16 }}>
        {!pa.available ? (
          <Empty msg={pa.detail || pa.reason || '研究段样本不足，未下判定'} />
        ) : (
          <>
            <div className="grid grid-4" style={{ marginBottom: 14 }}>
              <MiniStat label="组合净 beta（β=1 即等同指数）" value={fmt(pa.net_beta, 3)} tone={pa.leverage_like ? 'bad' : 'default'} />
              <MiniStat label="残差 alpha（日均净收益）" value={fmtSigned(pa.residual_alpha_net, 5)} tone={pa.residual_alpha_significant ? 'good' : 'default'} />
              <MiniStat label="残差 alpha |t|（≥2 显著）" value={fmt(pa.residual_alpha_t_nw == null ? null : Math.abs(pa.residual_alpha_t_nw), 2)} tone={pa.residual_alpha_significant ? 'good' : 'bad'} />
              <MiniStat label="beta 解释方差占比 R²" value={pct(r2)} tone={pa.beta_dominates_variance ? 'bad' : 'default'} />
            </div>

            {/* 方差分解条：市场 beta 解释 vs 残差（含 alpha） */}
            {betaShare != null && (
              <>
                <div style={{ fontSize: 12, color: color.textMuted, marginBottom: 6 }}>收益方差分解</div>
                <div style={{ display: 'flex', height: 26, borderRadius: 8, overflow: 'hidden', border: `1px solid ${color.border}`, marginBottom: 6 }}>
                  <div style={{ width: `${betaShare * 100}%`, background: color.warn, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#fff', fontSize: 11, fontFamily: font.mono }}>
                    {betaShare > 0.12 ? `市场 beta ${pct(betaShare)}` : ''}
                  </div>
                  <div style={{ width: `${(residShare ?? 0) * 100}%`, background: color.good, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#fff', fontSize: 11, fontFamily: font.mono }}>
                    {(residShare ?? 0) > 0.12 ? `残差(含 alpha) ${pct(residShare)}` : ''}
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 16, fontSize: 11, color: color.textMuted, flexWrap: 'wrap' }}>
                  <span><span style={{ color: color.warn }}>■</span> 市场 beta 解释 <span className="mono" style={{ color: color.text }}>{pct(betaShare)}</span>（大盘整体行情）</span>
                  <span><span style={{ color: color.good }}>■</span> 残差 <span className="mono" style={{ color: color.text }}>{pct(residShare)}</span>（含选股 alpha 与噪声）</span>
                </div>
              </>
            )}
            <div style={{ marginTop: 12, display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              {pa.leverage_like && <Badge tone="bad">净 beta&gt;1 显著 · 形同对指数加杠杆</Badge>}
              {pa.pseudo_alpha_suspected && <Badge tone="warn">疑似 beta 伪 alpha</Badge>}
              {pa.residual_alpha_significant && <Badge tone="good">残差 alpha 显著</Badge>}
            </div>
          </>
        )}
      </Card>

      {/* 剥离 beta 前后 IC */}
      {icc.available && (
        <Card title="剥离市场 beta 前后的 RankIC" hint={icc.beta_meta?.imputed_ratio != null ? `beta 填补占比 ${pct(icc.beta_meta.imputed_ratio)} · 指数 ${icc.beta_meta.index_code ?? ''}` : undefined} pad style={{ marginBottom: 16 }}>
          <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 12, lineHeight: 1.6 }}>
            从未中性化因子出发，分别对 style 代理、style+市场 beta 做横截面中性化后的 |RankIC|。
            beta 中性化后塌缩越多，越说明信号多来自市场暴露
            <span style={{ color: color.textMuted }}>（亦可能与市场因子共线，非充分证明无独立 alpha）</span>。
          </div>
          <div className="grid grid-3" style={{ marginBottom: 12 }}>
            <MiniStat label="style 中性化 |IC|" value={fmt(icc.ic_style_neutralized == null ? null : Math.abs(icc.ic_style_neutralized), 4)} tone="accent" />
            <MiniStat label="style + beta 中性化 |IC|" value={fmt(icc.ic_style_plus_beta_neutralized == null ? null : Math.abs(icc.ic_style_plus_beta_neutralized), 4)} />
            <MiniStat label="中性化后 IC 比（<0.5 警示）" value={fmt(icc.collapse_ratio, 3)} tone={icc.collapse_ratio != null && icc.collapse_ratio < 0.5 ? 'bad' : 'default'} />
          </div>
          <ReactECharts option={icOption} style={{ height: 140 }} />
        </Card>
      )}

      {/* 中性化阶梯（含统计风险 PCA 级，压力上界） */}
      {(icc.available || sn?.available) && (
        <Card title="中性化阶梯：alpha 经层层剥离后残存多少"
              hint={sn?.available ? `统计因子 ${sn.n_pc} 个 · 谱信号 ${sn.mp_signal_last ?? '—'} · q=${sn.q_last ?? '—'}` : undefined}
              pad style={{ marginBottom: 16 }}>
          <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 10, lineHeight: 1.6 }}>
            从未中性化因子出发，依次剥离 style 代理 → 市场 beta → 统计协方差方向（PCA）后的 |RankIC|。
            <b>统计风险级为压力测试上界，非"真 alpha 占比"</b>：塌缩既可能是 beta 伪 alpha，也可能是真信号与统计主方向共线被吸收，二者不可区分。
            统计 PC 为数据驱动协动、无经济标签，<b>非基本面行业/市值</b>。
          </div>
          <ReactECharts option={ladderOption} style={{ height: 150 }} />
          {sn?.available && (
            <div style={{ display: 'flex', gap: 8, marginTop: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              {sn.reliable === false && <Badge tone="warn">自由度不足 · collapse 不可靠</Badge>}
              {sn.reliable && <Badge tone="neutral">有效股票中位数 {sn.eff_stocks_median}（阈值 {sn.dof_min}）</Badge>}
              <span className="metric-chip"><span className="mk">PCA 后 / beta 后 IC 比</span><span className="mv">{fmt(sn.pca_collapse_ratio, 3)}</span></span>
              <span style={{ fontSize: 11, color: color.textFaint }}>跳过截面占比 {pct(sn.skipped_section_ratio)}</span>
            </div>
          )}
        </Card>
      )}

      {/* 容量曲线 */}
      {cap?.available && capOption && (() => {
        const rng = cap.capacity_aum_range;
        const upper = rng ? (cap.capacity_range_censored ? `≥ ${fmtAUM(rng[1])}` : fmtAUM(rng[1])) : null;
        const rangeText = rng ? `${fmtAUM(rng[0])} ~ ${upper}` : null;
        const undefText = cap.capacity_undefined_reason === 'base_sharpe_nonpositive'
          ? '无冲击基准净 Sharpe ≤ 0，不定义容量'
          : `容量 > 网格上界（≥ ${fmtAUM(cap.grid_max)}，未触及折半）`;
        return (
        <Card title="容量曲线：净 Sharpe 随投入资金衰减"
              hint={rangeText ? `容量约 ${rangeText}` : undefText}
              pad style={{ marginBottom: 16 }}>
          <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 10, lineHeight: 1.6 }}>
            用日均成交额（ADV）+ 平方根冲击成本，算净 Sharpe 随投入资金的衰减；容量定义为相对<b>无冲击基准</b>净 Sharpe 折半的 AUM。线为冲击系数 c 的敏感性区间。
            <b>容量为假设冲击模型下的近似区间，非事实</b>；ADV 为分钟级流动性的乐观上界（DATA_GAP）。
          </div>
          <ReactECharts option={capOption} style={{ height: 230 }} />
          <div style={{ display: 'flex', gap: 14, marginTop: 8, fontSize: 11.5, color: color.textMuted, flexWrap: 'wrap' }}>
            {rangeText
              ? <span>容量近似（净 Sharpe 折半）：<b style={{ color: color.text }}>{rangeText}</b>{cap.capacity_range_censored && <span style={{ color: color.textFaint }}>（上界乐观曲线超网格）</span>}</span>
              : <span>{undefText}</span>}
            {cap.adv_vol_missing_ratio != null && cap.adv_vol_missing_ratio > 0 && (
              <span style={{ color: color.textFaint }}>ADV/σ 缺失腿占比 {pct(cap.adv_vol_missing_ratio)}</span>)}
          </div>
        </Card>
        );
      })()}

      {/* 抗过拟合稳健性尽调（Round 6） */}
      {(data.cost_sensitivity?.available || data.subinterval_stability?.available || data.sampling_robustness?.available || data.param_neighborhood) && (
        <Card title="抗过拟合稳健性尽调" hint="研究段；多数好因子经不起扰动" pad style={{ marginBottom: 16 }}>
          <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 10, lineHeight: 1.6 }}>
            对已选因子在研究段做机构尽调式扰动：成本承压、子区间稳定、抽样敏感、参数邻域。均为历史描述、非预测。
          </div>
          <div className="grid grid-4" style={{ marginBottom: 10 }}>
            <MiniStat label="盈亏平衡成本(总 roundtrip)"
                      value={data.cost_sensitivity?.available ? (data.cost_sensitivity.breakeven_roundtrip_bps != null ? `${data.cost_sensitivity.breakeven_roundtrip_bps} bp` : '毛≤0') : '—'}
                      tone={(() => { const be = data.cost_sensitivity?.breakeven_roundtrip_bps; if (be == null) return 'default'; return be >= 30 ? 'good' : (be >= 20 ? 'default' : 'bad'); })()} />
            <MiniStat label="子区间同号一致性"
                      value={data.subinterval_stability?.available ? pct(data.subinterval_stability.sign_consistency) : '—'}
                      tone={data.subinterval_stability?.sign_consistency === 1 ? 'good' : (data.subinterval_stability?.available ? 'bad' : 'default')} />
            <MiniStat label="分块自助 IC 同号占比"
                      value={data.sampling_robustness?.block_bootstrap?.available ? pct(data.sampling_robustness.block_bootstrap.same_sign_ratio) : '—'}
                      tone={(data.sampling_robustness?.block_bootstrap?.same_sign_ratio ?? 0) >= 0.9 ? 'good' : (data.sampling_robustness?.block_bootstrap?.available ? 'bad' : 'default')} />
            <MiniStat label="参数邻域(家族窗)"
                      value={data.param_neighborhood?.available ? (data.param_neighborhood.degenerate ? '窗塌缩' : (data.param_neighborhood.same_sign_across_windows ? '同号' : '异号')) : '无邻窗'}
                      tone={data.param_neighborhood?.degenerate ? 'default' : (data.param_neighborhood?.same_sign_across_windows ? 'good' : 'default')} />
          </div>
          {data.subinterval_stability?.segments && (
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
              {data.subinterval_stability.segments.map((s, i) => (
                <span key={i} className="metric-chip"><span className="mk">段{i + 1}({s.n_days}d)</span><span className="mv">{fmtSigned(s.ic, 4)}</span></span>
              ))}
            </div>
          )}
          {data.sampling_robustness?.block_bootstrap?.available && (
            <div style={{ fontSize: 11.5, color: color.textMuted, lineHeight: 1.5 }}>
              分块自助：IC 均值 {fmtSigned(data.sampling_robustness.block_bootstrap.ic_mean, 4)} ± {fmt(data.sampling_robustness.block_bootstrap.ic_std, 4)}（块长 {data.sampling_robustness.block_bootstrap.block_len}，5–95 分位 {fmtSigned(data.sampling_robustness.block_bootstrap.pct_5, 4)}~{fmtSigned(data.sampling_robustness.block_bootstrap.pct_95, 4)}）。同号占比高仅表示历史估计稳定，非信号稳健。
            </div>
          )}
          {data.param_neighborhood?.degenerate && (
            <div style={{ fontSize: 11, color: color.textFaint, marginTop: 4, lineHeight: 1.5 }}>{data.param_neighborhood.note}</div>
          )}
        </Card>
      )}

      {/* 样本外 IC 衰减 */}
      <Card title="样本外 IC 衰减（市场随机循环的脚印）" hint={`${decay.n_folds} 折`} pad style={{ marginBottom: 16 }}>
        {insufficientDecay ? (
          <div className="card" style={{ background: color.warnSoft, border: `1px solid ${color.border}`, borderLeft: `3px solid ${color.warn}`, borderRadius: 8, padding: '10px 14px', fontSize: 12.5, color: color.warn, lineHeight: 1.6 }}>
            ⚠ {decay.detail}（折数不足，统计力不够，<b>不外推衰减趋势、不报半衰期</b>。诚实优先于虚假精确。）
          </div>
        ) : (
          <>
            <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 10, lineHeight: 1.6 }}>
              各折样本外 RankIC。逐折走弱提示该模式的超额正被市场套利消化；但<b>谁套利谁、何时失效不可预测</b>，
              此处仅为因子自身历史足迹的回顾性描述。
            </div>
            <div className="grid grid-3" style={{ marginBottom: 10 }}>
              <MiniStat label="方向" value={{ monotone_down: '单调走弱', down_biased: '偏弱', flat: '持平', up_biased: '偏强' }[decay.direction ?? ''] ?? '—'} tone={decay.decay_suspected ? 'bad' : 'default'} />
              <MiniStat label="末折/首折 IC 比" value={fmt(decay.last_over_first_ic, 3)} />
              <MiniStat label="各折符号一致性" value={pct(decay.oos_sign_consistency)} />
            </div>
            <ReactECharts option={decayOption} style={{ height: 180 }} />
          </>
        )}
      </Card>

      {/* 市场状态稳健性（择时依赖） */}
      <Card title="市场状态稳健性（择时依赖诊断）" pad style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12.5, color: color.textFaint, marginBottom: 12, lineHeight: 1.6 }}>
          因子若只在单一市场状态有效，其收益依赖踩中那个状态（择时），而非纯选股 alpha。
          小样本状态标 insufficient，不臆断。
        </div>
        <RegimeRow title="波动状态" f={data.regime_fragility.vol_regime} />
        <RegimeRow title="趋势状态" f={data.regime_fragility.trend_regime} />
      </Card>

      {/* 拥挤 / 容量 */}
      <Card title="拥挤 / 容量诊断" pad style={{ marginBottom: 16 }}>
        <div className="grid grid-3" style={{ marginBottom: 10 }}>
          <MiniStat label="平均换手（高→容量/成本敏感）" value={fmt(data.crowding.mean_turnover, 3)} tone={data.crowding.mean_turnover != null && data.crowding.mean_turnover > 0.8 ? 'bad' : 'default'} />
          <MiniStat label="有效持仓数" value={fmt(data.crowding.eff_holdings, 1)} />
          <MiniStat label="剥离经典因子后残差 IC（≈0→被覆盖）" value={fmtSigned(data.crowding.independent_residual_ic, 4)} tone={data.crowding.independent_residual_ic != null && Math.abs(data.crowding.independent_residual_ic) < 0.005 ? 'bad' : 'good'} />
        </div>
        <div style={{ fontSize: 12.5, color: color.textMuted, lineHeight: 1.6 }}>
          {data.crowding.crowded_flag && <Badge tone="warn">疑似拥挤交易</Badge>} {data.crowding.detail}
        </div>
      </Card>

      {/* 软门控 critic（pseudo_alpha_beta / low_capacity，medium 不否决） */}
      {data.critic && data.critic.objections.filter((o) => o.check === 'pseudo_alpha_beta' || o.check === 'low_capacity').map((o) => (
        <div key={o.check} className="card" style={{ background: color.warnSoft, border: `1px solid ${color.border}`, borderLeft: `3px solid ${color.warn}`, borderRadius: 8, padding: '10px 14px', fontSize: 12.5, color: color.warn, lineHeight: 1.6, marginBottom: 16 }}>
          ⚠ 软门控（medium，不否决）：{o.detail}
        </div>
      ))}

      <div style={{ fontSize: 11.5, color: color.textFaint, lineHeight: 1.6, padding: '4px 4px 0' }}>{data.note}</div>
    </div>
  );
};

const RegimeRow: React.FC<{ title: string; f: RegimeFragilityOne }> = ({ title, f }) => {
  let badge: React.ReactNode;
  if (f.fragile_flag == null) badge = <Badge tone="neutral">样本不足</Badge>;
  else if (f.fragile_flag) badge = <Badge tone="warn">{f.sign_flips ? '状态间变号' : '部分状态近乎失效'}</Badge>;
  else badge = <Badge tone="good">较稳健</Badge>;
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 0', borderTop: `1px solid ${color.border}`, flexWrap: 'wrap' }}>
      <span style={{ fontSize: 13, color: color.text, minWidth: 64 }}>{title}</span>
      {badge}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        {f.regime_ic && Object.entries(f.regime_ic).map(([k, v]) => (
          <span key={k} className="metric-chip"><span className="mk">{k}</span><span className="mv">{fmtSigned(v, 4)}</span></span>
        ))}
        {f.insufficient_regimes && f.insufficient_regimes.length > 0 && (
          <span style={{ fontSize: 11, color: color.textFaint }}>小样本：{f.insufficient_regimes.join('、')}</span>
        )}
      </div>
      <span style={{ fontSize: 11.5, color: color.textFaint, flexBasis: '100%' }}>{f.detail}</span>
    </div>
  );
};

export default AlphaBeta;
