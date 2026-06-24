// 客户端相关性工具：用各因子的 IC 时间序列（ic_timeseries_repr）在公共交易日上的
// 皮尔逊相关近似因子冗余度。|corr| 越高代表两个因子提供的信息越接近（冗余）。
import type { SingleFactor } from './types';

export interface CorrMatrix {
  ids: string[];
  matrix: (number | null)[][]; // [i][j] = corr(i, j)，[i][i] = 1
}

function pearson(a: number[], b: number[]): number | null {
  const n = a.length;
  if (n < 3) return null;
  let sa = 0, sb = 0;
  for (let i = 0; i < n; i++) { sa += a[i]; sb += b[i]; }
  const ma = sa / n, mb = sb / n;
  let cov = 0, va = 0, vb = 0;
  for (let i = 0; i < n; i++) {
    const da = a[i] - ma, db = b[i] - mb;
    cov += da * db; va += da * da; vb += db * db;
  }
  if (va === 0 || vb === 0) return null;
  return cov / Math.sqrt(va * vb);
}

/**
 * 取按 |RankIC| 排名前 topN 的因子，计算其 IC 时序两两相关。
 * 返回 null 表示数据不足（无法在客户端构建）。
 */
export function buildICCorrelation(sf: SingleFactor | null, topN = 12): CorrMatrix | null {
  if (!sf?.factors) return null;
  // 排名（无 ranking 时退化为 overall.rank_ic_mean）
  const ranked = sf.ranking
    ? [...sf.ranking].sort((x, y) => Math.abs(y.rank_ic) - Math.abs(x.rank_ic)).map((r) => r.factor_id)
    : Object.keys(sf.factors).sort(
        (x, y) =>
          Math.abs(sf.factors[y]?.overall?.rank_ic_mean ?? 0) -
          Math.abs(sf.factors[x]?.overall?.rank_ic_mean ?? 0),
      );

  // 每因子：trade_date -> rank_ic
  const series: Record<string, Map<string, number>> = {};
  const candidates: string[] = [];
  for (const fid of ranked) {
    const ts = sf.factors[fid]?.ic_timeseries_repr ?? [];
    if (ts.length < 3) continue;
    const m = new Map<string, number>();
    for (const p of ts) {
      if (p.rank_ic != null && !Number.isNaN(p.rank_ic)) m.set(p.trade_date, p.rank_ic);
    }
    if (m.size >= 3) {
      series[fid] = m;
      candidates.push(fid);
    }
    if (candidates.length >= topN) break;
  }
  if (candidates.length < 2) return null;

  const matrix: (number | null)[][] = candidates.map(() => candidates.map(() => null));
  for (let i = 0; i < candidates.length; i++) {
    matrix[i][i] = 1;
    for (let j = i + 1; j < candidates.length; j++) {
      const mi = series[candidates[i]], mj = series[candidates[j]];
      const common: string[] = [];
      for (const d of mi.keys()) if (mj.has(d)) common.push(d);
      const a = common.map((d) => mi.get(d) as number);
      const b = common.map((d) => mj.get(d) as number);
      const c = pearson(a, b);
      matrix[i][j] = c;
      matrix[j][i] = c;
    }
  }
  return { ids: candidates, matrix };
}
