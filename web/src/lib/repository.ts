import { demoRepository } from './demo-repository';
import type {
  BondEvent,
  BondSummary,
  CallTerm,
  ConversionPriceChange,
  DailyMetric,
  Explanation,
  FinancialReport,
  MarketDeviation,
  Meta,
  PutWindowPoint,
  ScenarioGrid,
  StudyResults,
} from './types';

export interface EventFilter {
  from?: string | undefined;
  to?: string | undefined;
  code?: string | undefined;
}

/** 頁面與 API 只透過這個介面取資料。接上 Neon 時另寫一個實作，換掉下面的匯出即可。 */
export interface Repository {
  getMeta(): Promise<Meta>;
  /** 包含已下櫃的債券 */
  listBonds(): Promise<BondSummary[]>;
  getBond(code: string): Promise<BondSummary | null>;
  /** 由舊到新，包含無成交的交易日 */
  getHistory(code: string): Promise<DailyMetric[]>;
  getConversionPrices(code: string): Promise<ConversionPriceChange[]>;
  getCallTerms(code: string): Promise<CallTerm[]>;
  getExplanation(code: string): Promise<Explanation | null>;
  /** 與 [from, to] 有重疊的事件，依開始日排序 */
  /** 沒有評價結果或已下櫃時為 null */
  getScenarios(code: string): Promise<ScenarioGrid | null>;
  /** 標的公司的財報比率，由舊到新 */
  getFinancials(stockId: string): Promise<FinancialReport[]>;
  listEvents(filter: EventFilter): Promise<BondEvent[]>;
  /** 全市場每日平均偏誤，由舊到新 */
  getMarketDeviation(): Promise<MarketDeviation[]>;
  /** 各特徵的平均 |SHAP|，由大到小 */
  getFactorImportance(): Promise<{ feature: string; meanAbsoluteShap: number }[]>;
  /** 已發生的賣回日前 60 至後 20 個交易日 */
  getPutWindow(): Promise<PutWindowPoint[]>;
  getStudyResults(): Promise<StudyResults>;
}

export const repository: Repository = demoRepository;
