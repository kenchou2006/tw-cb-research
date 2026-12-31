import { yearsBetween } from './dates';
import type { Bond, BondSummary, CallTerm, DailyMetric } from './types';

export function conversionValue(stockPrice: number, conversionPrice: number): number {
  return (100 / conversionPrice) * stockPrice;
}

export function conversionPremium(bondPrice: number | null, value: number | null): number | null {
  return bondPrice === null || value === null ? null : bondPrice / value - 1;
}

/** 正值代表市價高於理論價 */
export function priceDeviation(marketPrice: number | null, theoreticalPrice: number | null): number | null {
  if (marketPrice === null || theoreticalPrice === null) return null;
  return (marketPrice - theoreticalPrice) / theoreticalPrice;
}

/** 餘額相對發行總額減少的比例，包含轉換、賣回與買回 */
export function reducedRatio({ issueAmount, outstandingAmount }: Bond): number | null {
  return outstandingAmount === null ? null : 1 - outstandingAmount / issueAmount;
}

/**
 * 股價 ÷ 發行時的轉換價。轉換價可能調整過，所以不等於目前的轉換價值，
 * 只在沒有轉換價調整紀錄時用來粗略比較。
 */
export function issueParity({ bond, latest }: BondSummary): number | null {
  if (latest.stockClose === null || bond.issueConversionPrice === null) return null;
  return latest.stockClose / bond.issueConversionPrice;
}

/**
 * 以市價買進並持有到賣回日或到期日的報酬率。只適用票面利率為 0 的債券。
 * 不足一年時不年化，否則會把幾天的漲跌放大成不合理的數字。
 */
export function holdingReturn(
  price: number | null,
  redemption: { date: string; price: number } | null,
  today: string,
  couponRate: number,
): { total: number; annualized: number | null } | null {
  if (price === null || redemption === null || couponRate !== 0) return null;
  const years = yearsBetween(today, redemption.date);
  if (years < 0) return null;
  const growth = redemption.price / price;
  return { total: growth - 1, annualized: years >= 1 ? growth ** (1 / years) - 1 : null };
}

export const MONEYNESS_LABELS = { in: '價內', at: '價平', out: '價外' } as const;
export type Moneyness = keyof typeof MONEYNESS_LABELS;

/** 轉換價值 110 以上為價內，90 以下為價外 */
export function moneyness(value: number | null): Moneyness | null {
  if (value === null) return null;
  if (value >= 110) return 'in';
  return value <= 90 ? 'out' : 'at';
}

/** 截至最後一天，股價連續達到轉換價一定倍數的交易日數；不知道目前的轉換價時為 null */
export function callTriggerStreak(history: DailyMetric[], term: CallTerm): number | null {
  if (history.at(-1)?.conversionPrice == null) return null;
  let streak = 0;
  for (const day of history.toReversed()) {
    if (day.date < term.startDate || day.date > term.endDate) break;
    if (day.stockClose === null || day.conversionPrice === null) break;
    if (day.stockClose < day.conversionPrice * term.triggerRatio) break;
    streak++;
  }
  return streak;
}

/** 最新一次成交的偏誤，與約 days 個交易日前（或更早的最近一次成交）的偏誤 */
export function deviationChange(
  history: DailyMetric[],
  days: number,
): { from: number; to: number; fromDate: string; toDate: string } | null {
  const toIndex = history.findLastIndex((day) => day.deviation !== null);
  if (toIndex < days) return null;
  const from = history.slice(0, toIndex - days + 1).findLast((day) => day.deviation !== null);
  const to = history[toIndex]!;
  return from ? { from: from.deviation!, to: to.deviation!, fromDate: from.date, toDate: to.date } : null;
}

/** 最近 days 個有行情的交易日中沒有成交的比例；days 省略時用全部資料 */
export function untradedRatio(history: DailyMetric[], days = history.length): number | null {
  const quoted = history.filter((day) => day.volume !== null);
  const recent = quoted.slice(Math.max(quoted.length - days, 0));
  return recent.length > 0 ? recent.filter((day) => day.close === null).length / recent.length : null;
}
