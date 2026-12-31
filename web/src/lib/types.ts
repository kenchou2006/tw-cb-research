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
  /** 仍在流通時為 null */
  delistedDate: string | null;
  conversionStartDate: string;
  conversionEndDate: string;
  couponRate: number;
  maturityPrice: number;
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
  /** 理論價對轉換價值的敏感度，0 到 1 */
  delta: number | null;
  volatility: number | null;
  creditSpread: number | null;
  deviation: number | null;
}

export interface BondSummary {
  bond: Bond;
  latest: DailyMetric;
  lastTrade: { date: string; close: number } | null;
  /** 相對前一個成交價的漲跌幅；當日無成交時為 null */
  priceChange: number | null;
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

export interface CallTerm {
  kind: 'price_trigger' | 'small_balance';
  startDate: string;
  endDate: string;
  /** price_trigger：股價 ÷ 轉換價；small_balance：餘額 ÷ 發行總額 */
  triggerRatio: number;
  /** 須連續達到門檻的交易日數，只用於 price_trigger */
  triggerDays: number | null;
  redemptionPrice: number;
}

export interface MarketDeviation {
  date: string;
  /** 當日有成交的債券才計入 */
  average: number;
  median: number;
  count: number;
}

export type ConvergenceGroup = 'all' | 'liquid' | 'illiquid' | 'low_spread' | 'high_spread';

/** 由 pipeline 估計後寫入，網站只負責顯示 */
export interface StudyResults {
  convergence: {
    horizon: number;
    group: ConvergenceGroup;
    beta: number;
    standardError: number;
    observations: number;
  }[];
  /** 第 1 組的偏誤最低（市價相對理論價最低） */
  portfolios: { horizon: number; quintile: number; grossReturn: number; netReturn: number }[];
  models: { name: string; outOfSampleR2: number; meanAbsoluteError: number }[];
}
