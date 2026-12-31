import { demoRepository } from './demo-repository';
import type {
  BondEvent,
  BondSummary,
  ConversionPriceChange,
  DailyMetric,
  Explanation,
  Meta,
} from './types';

export interface EventFilter {
  from?: string | undefined;
  to?: string | undefined;
  code?: string | undefined;
}

/** 頁面與 API 只透過這個介面取資料。接上 Neon 時另寫一個實作，換掉下面的匯出即可。 */
export interface Repository {
  getMeta(): Promise<Meta>;
  listBonds(): Promise<BondSummary[]>;
  getBond(code: string): Promise<BondSummary | null>;
  /** 由舊到新，包含無成交的交易日 */
  getHistory(code: string): Promise<DailyMetric[]>;
  getConversionPrices(code: string): Promise<ConversionPriceChange[]>;
  getExplanation(code: string): Promise<Explanation | null>;
  /** 與 [from, to] 有重疊的事件，依開始日排序 */
  listEvents(filter: EventFilter): Promise<BondEvent[]>;
}

export const repository: Repository = demoRepository;
