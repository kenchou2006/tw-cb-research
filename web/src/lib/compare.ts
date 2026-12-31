import type { DailyMetric } from './types';

export const RANGES = { '3m': '3 個月', '6m': '6 個月', '1y': '1 年' } as const;
export type Range = keyof typeof RANGES;
const TRADING_DAYS: Record<Range, number> = { '3m': 63, '6m': 126, '1y': 252 };
const TRADING_DAYS_PER_YEAR = 252;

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
  /** 由高點回落的最大幅度，為 0 或負值 */
  maxDrawdown: number;
}

export interface Comparison {
  /** 可轉債與股票都以第一個有成交的日子為 100；無成交日的可轉債為 null */
  points: { date: string; bond: number | null; stock: number }[];
  /** 可轉債成交日不足兩天時為 null */
  stats: {
    bond: AssetStats;
    stock: AssetStats;
    /** 股票上漲（下跌）期間，可轉債平均報酬 ÷ 股票平均報酬 */
    upParticipation: number | null;
    downParticipation: number | null;
    tradedDays: number;
    totalDays: number;
  } | null;
}

function assetStats(prices: number[], elapsedDays: number): AssetStats {
  let peak = prices[0]!;
  let maxDrawdown = 0;
  let squared = 0;
  for (let i = 1; i < prices.length; i++) {
    const price = prices[i]!;
    peak = Math.max(peak, price);
    maxDrawdown = Math.min(maxDrawdown, price / peak - 1);
    squared += Math.log(price / prices[i - 1]!) ** 2;
  }
  return {
    totalReturn: prices.at(-1)! / prices[0]! - 1,
    // 相鄰成交日的間隔不一定是一天，所以除以實際經過的交易日數
    annualizedVolatility: Math.sqrt((squared / elapsedDays) * TRADING_DAYS_PER_YEAR),
    maxDrawdown,
  };
}

function participation(pairs: { bond: number; stock: number }[]): number | null {
  const stock = pairs.reduce((sum, pair) => sum + pair.stock, 0);
  if (stock === 0) return null;
  return pairs.reduce((sum, pair) => sum + pair.bond, 0) / stock;
}

/**
 * 只用可轉債有成交的日子計算，股票也取同一批日子，兩邊才可比。
 * 用前一次成交價填補無成交日會低估可轉債的波動度。
 */
export function compareSeries(history: DailyMetric[]): Comparison {
  const traded = history.flatMap((day, index) =>
    day.close === null ? [] : [{ index, bond: day.close, stock: day.stockAdjustedClose }],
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
      stock: (day.stockAdjustedClose / first.stock) * 100,
    })),
    stats: {
      bond: assetStats(traded.map((day) => day.bond), elapsed),
      stock: assetStats(traded.map((day) => day.stock), elapsed),
      upParticipation: participation(pairs.filter((pair) => pair.stock > 0)),
      downParticipation: participation(pairs.filter((pair) => pair.stock < 0)),
      tradedDays: traded.length,
      totalDays: elapsed + 1,
    },
  };
}
