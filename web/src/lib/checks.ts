import { addMonths } from './dates';
import { callTriggerStreak } from './metrics';
import type { BondEvent, BondSummary, CallTerm, DailyMetric, FinancialReport, ScenarioGrid } from './types';

/** 每張面額 10 萬元，價格以每 100 元面額計 */
export const UNITS_PER_BOND = 1000;

export interface PutPressure {
  /** 合計範圍：同公司、賣回日在 [from, to) 的債券，也就是未來 12 個月 */
  from: string;
  to: string;
  bonds: {
    code: string;
    name: string;
    putDate: string;
    putPrice: number | null;
    outstandingAmount: number | null;
    isSecured: boolean;
    /** 假設餘額全部賣回；缺少餘額或賣回價時為 null */
    amount: number | null;
  }[];
  /** 任何一檔缺少資料時為 null，避免低估 */
  total: number | null;
  report: { year: number; quarter: number; publishedDate: string } | null;
  /** 有財報但為 null，表示這類公司（例如金融業）不分列流動資產 */
  currentAssets: number | null;
  /** 流動資產 − 流動負債 */
  workingCapital: number | null;
  shareOfCurrentAssets: number | null;
  /** 營運資金為零或負值時沒有意義，為 null */
  shareOfWorkingCapital: number | null;
}

/** 整家公司的數字，同公司各檔債券相同；已下櫃時為 null */
export function putPressure(
  { bond }: BondSummary,
  all: BondSummary[],
  financials: FinancialReport[],
  today: string,
): PutPressure | null {
  if (bond.delistedDate !== null) return null;
  const to = addMonths(today, 12);
  const bonds = all
    .flatMap(({ bond: { code, name, stockId, delistedDate, nextPutDate, nextPutPrice, outstandingAmount, isSecured } }) =>
      stockId === bond.stockId && delistedDate === null && nextPutDate !== null && nextPutDate >= today && nextPutDate < to
        ? [
            {
              code,
              name,
              putDate: nextPutDate,
              putPrice: nextPutPrice,
              outstandingAmount,
              isSecured,
              amount: outstandingAmount === null || nextPutPrice === null ? null : (outstandingAmount * nextPutPrice) / 100,
            },
          ]
        : [],
    )
    .sort((a, b) => a.putDate.localeCompare(b.putDate) || a.code.localeCompare(b.code));
  const total = bonds.reduce<number | null>((sum, { amount }) => (sum === null || amount === null ? null : sum + amount), 0);
  const report = financials.at(-1) ?? null;
  const currentAssets = report?.currentAssets ?? null;
  const currentLiabilities = report?.currentLiabilities ?? null;
  const workingCapital = currentAssets === null || currentLiabilities === null ? null : currentAssets - currentLiabilities;
  return {
    from: today,
    to,
    bonds,
    total,
    report: report && { year: report.year, quarter: report.quarter, publishedDate: report.publishedDate },
    currentAssets,
    workingCapital,
    shareOfCurrentAssets: total !== null && currentAssets ? total / currentAssets : null,
    shareOfWorkingCapital: total !== null && workingCapital !== null && workingCapital > 0 ? total / workingCapital : null,
  };
}

export interface Credibility {
  date: string;
  /** 股價不變時，波動度與信用利差各種組合的數量與理論價範圍 */
  count: number;
  low: number;
  high: number;
  maxVolatilityChange: number;
  maxSpreadChange: number;
  /** 當天的市價；無成交或沒有行情時為 null */
  close: number | null;
  /** 沒有當天的行情時為 null */
  traded: boolean | null;
  /** 市價低於（高於）所有組合的理論價為 below（above），否則為 mixed；沒有市價時為 null */
  direction: 'below' | 'above' | 'mixed' | null;
}

/**
 * 換一組波動度與信用利差後，偏誤的方向是否仍然相同。
 * 股價是當天已知的數字，不是模型假設，所以只看股價不變的情境。
 */
export function credibility(history: DailyMetric[], grid: ScenarioGrid | null): Credibility | null {
  const points = grid?.points.filter((point) => point.stockChange === 0) ?? [];
  if (grid === null || points.length < 2) return null;
  const prices = points.map((point) => point.theoreticalPrice);
  const [low, high] = [Math.min(...prices), Math.max(...prices)];
  const day = history.find(({ date }) => date === grid.date);
  const close = day?.close ?? null;
  return {
    date: grid.date,
    count: points.length,
    low,
    high,
    maxVolatilityChange: Math.max(...points.map((point) => Math.abs(point.volatilityChange))),
    maxSpreadChange: Math.max(...points.map((point) => Math.abs(point.creditSpreadChange))),
    close,
    traded: day?.volume == null ? null : close !== null,
    direction: close === null ? null : close < low ? 'below' : close > high ? 'above' : 'mixed',
  };
}

export interface CallNotice {
  announcedDate: string;
  redemptionDate: string | null;
  lastTradingDate: string | null;
  lastConversionDate: string | null;
  redemptionPrice: number | null;
}

export type ConversionStatus = 'open' | 'not_started' | 'ended';

export interface InactionCost {
  /** 已公告、還沒到贖回日的贖回 */
  notice: CallNotice | null;
  /** 目前適用的贖回條款；days 為 null 表示無法判斷 */
  trigger: { days: number | null; required: number; ratio: number } | null;
  /** 有公告時以公告為準，否則是轉換期間的最後一天 */
  lastConversionDate: string | null;
  conversionValue: number | null;
  redemptionPrice: number | null;
  /** 現在能不能申請轉換；不考慮暫時的停止轉換 */
  conversion: ConversionStatus;
  /** 不轉換而被贖回時，每張少拿的金額；負值表示贖回價較高，不能轉換時為 null */
  lossPerBond: number | null;
}

/** 不轉換而以 redemptionPrice 被贖回的結果 */
export function idleOutcome(
  { bond, latest }: BondSummary,
  notice: CallNotice | null,
  redemptionPrice: number | null,
  today: string,
): Pick<InactionCost, 'conversion' | 'lossPerBond'> {
  const last = notice?.lastConversionDate ?? bond.conversionEndDate;
  const conversion =
    last !== null && today > last ? 'ended' : bond.conversionStartDate !== null && today < bond.conversionStartDate ? 'not_started' : 'open';
  return {
    conversion,
    lossPerBond:
      conversion !== 'open' || latest.conversionValue === null || redemptionPrice === null
        ? null
        : (latest.conversionValue - redemptionPrice) * UNITS_PER_BOND,
  };
}

/** 還沒到贖回日的贖回公告 */
export function activeNotice(events: BondEvent[], today: string): CallNotice | null {
  const event = events.findLast(
    ({ type, startDate, endDate }) => type === 'call' && startDate <= today && (endDate === null || endDate >= today),
  );
  return (
    event?.call && {
      announcedDate: event.startDate,
      redemptionDate: event.endDate,
      ...event.call,
    }
  ) ?? null;
}

export function inactionCost(
  summary: BondSummary,
  history: DailyMetric[],
  callTerms: CallTerm[],
  events: BondEvent[],
  today: string,
): InactionCost | null {
  const { bond, latest } = summary;
  if (bond.delistedDate !== null) return null;
  const notice = activeNotice(events, today);
  const term = callTerms.find(
    ({ kind, startDate, endDate }) => kind === 'price_trigger' && startDate <= latest.date && latest.date <= endDate,
  );
  // 有公告卻不知道贖回價時，不用條款的贖回價代替
  const redemptionPrice = notice ? notice.redemptionPrice : (term?.redemptionPrice ?? null);
  return {
    notice,
    trigger: term?.triggerDays ? { days: callTriggerStreak(history, term), required: term.triggerDays, ratio: term.triggerRatio } : null,
    lastConversionDate: notice ? notice.lastConversionDate : bond.conversionEndDate,
    conversionValue: latest.conversionValue,
    redemptionPrice,
    ...idleOutcome(summary, notice, redemptionPrice, today),
  };
}
