import type { DailyMetric } from './types';

export const RANGES = { '3m': '3 個月', '6m': '6 個月', '1y': '1 年' } as const;
export type Range = keyof typeof RANGES;
const TRADING_DAYS: Record<Range, number> = { '3m': 63, '6m': 126, '1y': 252 };
/** 2021–2026 年臺股平均每年約 244 個交易日，和評價程式相同 */
const TRADING_DAYS_PER_YEAR = 244;
/** 成交日太少時，漲跌參與程度的估計不可靠，不顯示 */
const MIN_REGRESSION_PAIRS = 20;

export function parseRange(value: string | null | undefined): Range | null {
  if (value === undefined || value === null || value === '') return '1y';
  return Object.hasOwn(RANGES, value) ? (value as Range) : null;
}

export function sliceRange(history: DailyMetric[], range: Range): DailyMetric[] {
  return history.slice(-(TRADING_DAYS[range] + 1));
}

export interface AssetStats {
  totalReturn: number;
  annualizedVolatility: number;
  /** 只計入負報酬的年化標準差 */
  downsideDeviation: number;
  /** 由高點回落的最大幅度，為 0 或負值 */
  maxDrawdown: number;
}

export interface Comparison {
  /** 可轉債與股票都以第一個有成交的日子為 100；無成交日的可轉債為 null */
  points: { date: string; bond: number | null; stock: number | null }[];
  /** 可轉債成交日不足兩天時為 null */
  stats: {
    bond: AssetStats;
    stock: AssetStats;
    /** r債 = α + β⁺·max(r股, 0) + β⁻·min(r股, 0)。配對不足時為 null */
    participation: { up: number; down: number } | null;
    /** 期間內 Delta × 轉換價值 ÷ 理論價的平均，可與上面兩個係數對照 */
    modelParticipation: number | null;
    tradedDays: number;
    totalDays: number;
  } | null;
}

function assetStats(prices: number[], elapsedDays: number): AssetStats {
  let peak = prices[0]!;
  let maxDrawdown = 0;
  let squared = 0;
  let downsideSquared = 0;
  for (let i = 1; i < prices.length; i++) {
    const price = prices[i]!;
    peak = Math.max(peak, price);
    maxDrawdown = Math.min(maxDrawdown, price / peak - 1);
    const logReturn = Math.log(price / prices[i - 1]!);
    squared += logReturn ** 2;
    downsideSquared += Math.min(logReturn, 0) ** 2;
  }
  // 相鄰成交日的間隔不一定是一天，所以除以實際經過的交易日數
  const annualize = (sum: number) => Math.sqrt((sum / elapsedDays) * TRADING_DAYS_PER_YEAR);
  return {
    totalReturn: prices.at(-1)! / prices[0]! - 1,
    annualizedVolatility: annualize(squared),
    downsideDeviation: annualize(downsideSquared),
    maxDrawdown,
  };
}

const mean = (values: number[]) => values.reduce((sum, value) => sum + value, 0) / values.length;

/** 含截距的最小平方法，兩個解釋變數為股票的漲幅與跌幅 */
function participation(pairs: { bond: number; stock: number }[]): { up: number; down: number } | null {
  if (pairs.length < MIN_REGRESSION_PAIRS) return null;
  const up = pairs.map((pair) => Math.max(pair.stock, 0));
  const down = pairs.map((pair) => Math.min(pair.stock, 0));
  const bond = pairs.map((pair) => pair.bond);
  const covariance = (a: number[], b: number[]) => {
    const [meanA, meanB] = [mean(a), mean(b)];
    return mean(a.map((value, i) => (value - meanA) * (b[i]! - meanB)));
  };
  const uu = covariance(up, up);
  const dd = covariance(down, down);
  const ud = covariance(up, down);
  const ub = covariance(up, bond);
  const db = covariance(down, bond);
  const determinant = uu * dd - ud ** 2;
  if (determinant <= 1e-12 * uu * dd) return null;
  return { up: (ub * dd - db * ud) / determinant, down: (db * uu - ub * ud) / determinant };
}

function modelParticipation(history: DailyMetric[]): number | null {
  const values = history.flatMap((day) =>
    day.delta === null || day.theoreticalPrice === null || day.conversionValue === null
      ? []
      : [(day.delta * day.conversionValue) / day.theoreticalPrice],
  );
  return values.length > 0 ? mean(values) : null;
}

/**
 * 只用可轉債有成交的日子計算，股票也取同一批日子，兩邊才可比。
 * 用前一次成交價填補無成交日會低估可轉債的波動度。
 */
export function compareSeries(history: DailyMetric[]): Comparison {
  const traded = history.flatMap((day, index) =>
    day.close === null || day.stockAdjustedClose === null ? [] : [{ index, bond: day.close, stock: day.stockAdjustedClose }],
  );
  const first = traded[0];
  const last = traded.at(-1);
  if (!first || !last || first === last) return { points: [], stats: null };

  const pairs = traded.slice(1).map((day, i) => ({
    bond: day.bond / traded[i]!.bond - 1,
    stock: day.stock / traded[i]!.stock - 1,
  }));
  const elapsed = last.index - first.index;

  return {
    points: history.slice(first.index, last.index + 1).map((day) => ({
      date: day.date,
      bond: day.close === null ? null : (day.close / first.bond) * 100,
      stock: day.stockAdjustedClose === null ? null : (day.stockAdjustedClose / first.stock) * 100,
    })),
    stats: {
      bond: assetStats(traded.map((day) => day.bond), elapsed),
      stock: assetStats(traded.map((day) => day.stock), elapsed),
      participation: participation(pairs),
      modelParticipation: modelParticipation(history),
      tradedDays: traded.length,
      totalDays: elapsed + 1,
    },
  };
}
