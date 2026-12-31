// 欄位對應 db/migrations 裡 web schema 的 view。
// 價格以每 100 元面額計，比率為小數，日期為 YYYY-MM-DD。

export interface Meta {
  /** true 時全站顯示假資料警語 */
  isDemo: boolean;
  dataDate: string;
  sources: { name: string; attribution: string }[];
}

export interface Bond {
  code: string;
  name: string;
  stockId: string;
  stockName: string;
  issueDate: string;
  maturityDate: string;
  issueAmount: number;
  outstandingAmount: number;
  isSecured: boolean;
  guarantor: string | null;
  nextPutDate: string | null;
  nextPutPrice: number | null;
}

export interface DailyMetric {
  date: string;
  /** 當日沒有成交時為 null，不以參考價代替 */
  close: number | null;
  volume: number;
  stockClose: number;
  /** 還原股價，只用來算報酬 */
  stockAdjustedClose: number;
  conversionPrice: number;
  conversionValue: number;
  premium: number | null;
  theoreticalPrice: number | null;
  delta: number | null;
  volatility: number | null;
  creditSpread: number | null;
  deviation: number | null;
}

export interface BondSummary {
  bond: Bond;
  latest: DailyMetric;
  lastTrade: { date: string; close: number } | null;
}

export type EventType =
  | 'listing'
  | 'put'
  | 'maturity'
  | 'conversion_price_change'
  | 'conversion_suspension'
  | 'call'
  | 'delisting';

export interface BondEvent {
  code: string;
  bondName: string;
  type: EventType;
  startDate: string;
  endDate: string | null;
  note: string | null;
}

export interface ConversionPriceChange {
  effectiveDate: string;
  price: number;
  reason: 'issue' | 'dividend' | 'capital_change' | 'reset' | 'other';
}

export interface Explanation {
  date: string;
  /** baseValue + 各 shapValue 的總和 = predictedDeviation */
  baseValue: number;
  predictedDeviation: number;
  contributions: { feature: string; shapValue: number }[];
}
