import { UNITS_PER_BOND, type CallNotice } from './checks';
import { daysBetween } from './dates';
import { formatNumber } from './format';
import type { BondSummary } from './types';

/** 哪一天、以多少錢拿回本金。價格以每 100 元面額計 */
export interface Payback {
  kind: 'call' | 'put' | 'maturity';
  date: string | null;
  price: number | null;
}

/** 已公告贖回時，原本的賣回與到期不會發生 */
export function paybackOf({ bond }: BondSummary, notice: CallNotice | null): Payback {
  if (notice) return { kind: 'call', date: notice.redemptionDate, price: notice.redemptionPrice };
  if (bond.nextPutDate !== null) return { kind: 'put', date: bond.nextPutDate, price: bond.nextPutPrice };
  return { kind: 'maturity', date: bond.maturityDate, price: bond.maturityPrice };
}

export const PAYBACK_LABELS = { call: '公司贖回', put: '賣回', maturity: '到期' } as const;

/** 每 100 元面額的價格換成一張的金額 */
export const perBond = (price: number | null): number | null => (price === null ? null : Math.round(price * UNITS_PER_BOND));
export const formatPerBond = (price: number | null): string => (price === null ? '不知道' : `${formatNumber(perBond(price), 0)} 元`);

/** 一段時間的長短：90 天以內寫天數，兩年以內寫月數 */
export function spanText(days: number): string {
  if (days === 0) return '今天';
  if (days <= 90) return `${days} 天`;
  const months = Math.round(days / 30.44);
  return months < 24 ? `${months} 個月` : `${formatNumber(days / 365.25, 1)} 年`;
}

/** 近的日期不寫年份，遠的才寫，避免看錯年 */
export function dayText(date: string, today: string): string {
  const day = `${Number(date.slice(5, 7))} 月 ${Number(date.slice(8))} 日`;
  return Math.abs(daysBetween(today, date)) <= 150 ? day : `${date.slice(0, 4)} 年 ${day}`;
}

/**
 * 使用者輸入的買價。有人用每 100 元的報價（98.5），也有人輸入一張的總價（98500），兩種都接受。
 * 沒有輸入時是 null；看不懂時是 'invalid'。
 */
export function parseCost(raw: string | null): number | 'invalid' | null {
  const text = raw?.replace(/[,，\s元]/g, '') ?? '';
  if (text === '') return null;
  const value = Number(text);
  if (value >= 10 && value < 1000) return value;
  if (value >= 10 * UNITS_PER_BOND && value < 1000 * UNITS_PER_BOND) return value / UNITS_PER_BOND;
  return 'invalid';
}
