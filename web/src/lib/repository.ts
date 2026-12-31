import { env } from 'cloudflare:workers';
import { demoRepository } from './demo-repository';
import { createPostgresRepository } from './postgres-repository';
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

/** 頁面與 API 只透過這個介面取資料。沒有資料時回傳空陣列或 null，不補假值。 */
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
  /** 沒有評價結果或已下櫃時為 null */
  getScenarios(code: string): Promise<ScenarioGrid | null>;
  /** 標的公司的財報比率，由舊到新 */
  getFinancials(stockId: string): Promise<FinancialReport[]>;
  /** 與 [from, to] 有重疊的事件，依開始日排序。贖回日未知的贖回視為持續到下櫃 */
  listEvents(filter: EventFilter): Promise<BondEvent[]>;
  /** 全市場每日平均偏誤，由舊到新 */
  getMarketDeviation(): Promise<MarketDeviation[]>;
  /** 各特徵的平均 |SHAP|，由大到小 */
  getFactorImportance(): Promise<{ feature: string; meanAbsoluteShap: number }[]>;
  /** 已發生的賣回日前 60 至後 20 個交易日 */
  getPutWindow(): Promise<PutWindowPoint[]>;
  getStudyResults(): Promise<StudyResults>;
}

const databaseUrl = () => env.HYPERDRIVE?.connectionString;

// Workers 不能跨請求共用連線，所以每個請求一個；同一頁的元件共用同一個
const byRequest = new WeakMap<Request, Repository>();

/** 有設定資料庫就讀資料庫，否則使用示範資料。資料庫出錯時會回報錯誤，不會改用示範資料。 */
export function repositoryFor(request: Request): Repository {
  const url = databaseUrl();
  if (!url) return demoRepository;
  let repository = byRequest.get(request);
  if (!repository) byRequest.set(request, (repository = createPostgresRepository(url)));
  return repository;
}
