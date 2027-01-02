// 欄位對應 db/migrations 裡 web schema 的 view。
// 價格以每 100 元面額計，比率為小數，日期為 YYYY-MM-DD。

export interface Meta {
  /** true 時全站顯示假資料警語 */
  isDemo: boolean;
  /** false 時沒有任何可轉債逐檔行情，市價、溢價率與偏誤都會是 null */
  hasBondQuotes: boolean;
  /** 最新的行情日期 */
  dataDate: string;
  /** 臺灣的今天，期限和剩餘天數從這天算起。示範資料固定是行情日期 */
  today: string;
  sources: { name: string; attribution: string; url: string | null; dataDate: string | null }[];
  /** 目前發布的模型版本 */
  models: ModelVersion[];
}

export interface ModelVersion {
  kind: 'valuation' | 'deviation' | 'study';
  version: string;
  /** 訓練資料的最後一天，只用於 deviation */
  trainEndDate: string | null;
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
  conversionStartDate: string | null;
  conversionEndDate: string | null;
  /** 發行時的轉換價，之後可能調整過 */
  issueConversionPrice: number | null;
  couponRate: number;
  maturityPrice: number | null;
  issueAmount: number;
  outstandingAmount: number | null;
  isSecured: boolean;
  guarantor: string | null;
  nextPutDate: string | null;
  nextPutPrice: number | null;
}

/** 流通期間內，標的股票每個交易日一筆 */
export interface DailyMetric {
  date: string;
  /** 當日沒有成交時為 null，不以參考價代替 */
  close: number | null;
  /** 0 = 當日無成交；null = 沒有這一天的可轉債行情 */
  volume: number | null;
  stockClose: number | null;
  /** 還原股價，只用來算報酬；沒有除權息資料時為 null */
  stockAdjustedClose: number | null;
  /** 不確定當時的轉換價時為 null，不以發行時的轉換價代替 */
  conversionPrice: number | null;
  conversionValue: number | null;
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
  /** 還沒有任何每日資料時，除日期外都是 null */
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
  /** 贖回公告的內容，不知道的為 null；其他事件為 null。startDate 是公告日，endDate 是贖回日 */
  call: { lastTradingDate: string | null; lastConversionDate: string | null; redemptionPrice: number | null } | null;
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

export type ConvergenceGroup = 'all' | 'liquid' | 'illiquid' | 'low_spread' | 'high_spread' | 'stable' | 'unstable';

/** 由 pipeline 估計後寫入，網站只負責顯示 */
export interface StudyResults {
  convergence: {
    horizon: number;
    group: ConvergenceGroup;
    beta: number;
    standardError: number;
    /** 95% 信賴區間；舊版本沒有儲存時為 null */
    low: number | null;
    high: number | null;
    observations: number;
  }[];
  /** 影響因素、穩健性檢驗與股債參與程度的係數；同一項研究的列相鄰 */
  regressions: {
    study: string;
    variable: string;
    coefficient: number;
    low: number;
    high: number;
    observations: number;
  }[];
  /** 第 1 組的偏誤最低（市價相對理論價最低） */
  portfolios: { horizon: number; quintile: number; grossReturn: number; netReturn: number }[];
  models: { name: string; outOfSampleR2: number; meanAbsoluteError: number }[];
}

/** 由 pipeline 事先算好；網站只查結果，不做評價 */
export interface ScenarioGrid {
  date: string;
  points: {
    /** 股價變動比率，0.1 = 上漲 10% */
    stockChange: number;
    /** 年化波動度的增減，0.05 = 增加 5 個百分點 */
    volatilityChange: number;
    creditSpreadChange: number;
    theoreticalPrice: number;
  }[];
}

/** 損益項目為當年度累計值。金融業沒有流動資產與流動負債，比率為 null。 */
export interface FinancialReport {
  year: number;
  quarter: number;
  /** 最早可以使用這份數字的日期 */
  publishedDate: string;
  debtRatio: number;
  currentRatio: number | null;
  currentAssets: number | null;
  currentLiabilities: number | null;
  operatingMargin: number | null;
  netMargin: number | null;
}

export interface PutWindowPoint {
  /** 距賣回日的交易日數，負值為賣回日之前 */
  offset: number;
  averageDeviation: number;
  averageAbsoluteDeviation: number;
  count: number;
}
