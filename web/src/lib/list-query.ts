import { daysBetween, yearsBetween } from './dates';
import { holdingReturn, issueParity, reducedRatio } from './metrics';
import type { BondSummary } from './types';

export const TABS = {
  all: { label: '全部', hint: '所有流通中的可轉債' },
  new: { label: '剛發行', hint: '發行未滿 90 天' },
  put: { label: '一年內可以賣回', hint: '下一個賣回日在 365 天內' },
  maturing: { label: '一年內到期', hint: '到期日在 365 天內' },
  'low-premium': { label: '溢價率 5% 以下', hint: '市價和換成股票的價值差不多' },
  'below-model': { label: '市價低於理論價', hint: '市價比模型算的低' },
  delisted: { label: '已下櫃', hint: '已經還清或提前贖回，只留紀錄' },
} as const;
export type Tab = keyof typeof TABS;
/** 需要可轉債市價才有結果的頁籤 */
export const QUOTE_TABS: readonly Tab[] = ['low-premium', 'below-model'];

/** 列表一次只看一種問題，欄位才不會混在一起；要一次看完時選「全部欄位」 */
export const VIEWS = {
  payback: { label: '拿回本金', tabs: ['all', 'put', 'maturing', 'new', 'delisted'] },
  convert: { label: '換成股票', tabs: ['all', 'low-premium', 'new', 'delisted'] },
  theory: { label: '市價和理論價', tabs: ['all', 'below-model', 'delisted'] },
  all: { label: '全部欄位', tabs: ['all', 'put', 'maturing', 'new', 'low-premium', 'below-model', 'delisted'] },
} as const satisfies Record<string, { label: string; tabs: readonly Tab[] }>;
export type View = keyof typeof VIEWS;
export const parseView = (raw: string | null): View => (raw !== null && Object.hasOwn(VIEWS, raw) ? (raw as View) : 'payback');

export const SORT_KEYS = ['code', 'price', 'value', 'premium', 'theory', 'deviation', 'years', 'put', 'putReturn', 'stock', 'issuePrice', 'issueParity', 'putPrice', 'reduced'] as const;
export type SortKey = (typeof SORT_KEYS)[number];

export interface ListQuery {
  tab: Tab;
  q: string;
  priceMax: number | null;
  premiumMax: number | null;
  yearsMax: number | null;
  secured: 'yes' | 'no' | null;
  deviationMax: number | null;
  sort: SortKey;
  dir: 'asc' | 'desc';
}

/** 不合法的值會用預設值代替，並把參數名稱放進 errors。百分比參數以 % 為單位。 */
export function parseListQuery(params: URLSearchParams): { query: ListQuery; errors: string[] } {
  const errors: string[] = [];

  const choice = <T extends string>(name: string, allowed: readonly T[]): T | null => {
    const raw = params.get(name);
    if (!raw) return null;
    if ((allowed as readonly string[]).includes(raw)) return raw as T;
    errors.push(name);
    return null;
  };
  const number = (name: string): number | null => {
    const raw = params.get(name)?.trim();
    if (!raw) return null;
    const value = Number(raw);
    if (Number.isFinite(value)) return value;
    errors.push(name);
    return null;
  };

  const query: ListQuery = {
    tab: choice('tab', Object.keys(TABS) as Tab[]) ?? 'all',
    q: params.get('q')?.trim() ?? '',
    priceMax: number('priceMax'),
    premiumMax: number('premiumMax'),
    yearsMax: number('yearsMax'),
    secured: choice('secured', ['yes', 'no']),
    deviationMax: number('deviationMax'),
    sort: choice('sort', SORT_KEYS) ?? 'code',
    dir: choice('dir', ['asc', 'desc']) ?? 'asc',
  };
  return { query, errors };
}

/** 持有到下一個賣回日的報酬率 */
export function putReturn({ bond, latest }: BondSummary): ReturnType<typeof holdingReturn> {
  const put = bond.nextPutDate && bond.nextPutPrice ? { date: bond.nextPutDate, price: bond.nextPutPrice } : null;
  return holdingReturn(latest.close, put, latest.date, bond.couponRate);
}

const atMost = (value: number | null, max: number | null) => max === null || (value !== null && value <= max);

function matchesTab({ bond, latest }: BondSummary, tab: Tab, today: string): boolean {
  if ((bond.delistedDate !== null) !== (tab === 'delisted')) return false;
  switch (tab) {
    case 'delisted':
    case 'all':
      return true;
    case 'new':
      return daysBetween(bond.issueDate, today) < 90;
    case 'put': {
      if (!bond.nextPutDate) return false;
      const days = daysBetween(today, bond.nextPutDate);
      return days >= 0 && days <= 365;
    }
    case 'maturing': {
      const days = daysBetween(today, bond.maturityDate);
      return days >= 0 && days <= 365;
    }
    case 'low-premium':
      return latest.premium !== null && latest.premium <= 0.05;
    case 'below-model':
      return latest.deviation !== null && latest.deviation < 0;
  }
}

function sortValue(item: BondSummary, key: SortKey): string | number | null {
  const { bond, latest } = item;
  switch (key) {
    case 'code':
      return bond.code;
    case 'price':
      return latest.close;
    case 'value':
      return latest.conversionValue;
    case 'premium':
      return latest.premium;
    case 'theory':
      return latest.theoreticalPrice;
    case 'deviation':
      return latest.deviation;
    case 'years':
      return bond.maturityDate;
    case 'put':
      return bond.nextPutDate;
    case 'putReturn':
      return putReturn(item)?.total ?? null;
    case 'stock':
      return latest.stockClose;
    case 'issuePrice':
      return bond.issueConversionPrice;
    case 'issueParity':
      return issueParity(item);
    case 'putPrice':
      return bond.nextPutPrice ?? bond.maturityPrice;
    case 'reduced':
      return reducedRatio(bond);
  }
}

export function applyListQuery(all: BondSummary[], query: ListQuery, today: string): BondSummary[] {
  const needle = query.q.toLowerCase();
  const percent = (value: number | null) => (value === null ? null : value / 100);
  const sign = query.dir === 'asc' ? 1 : -1;

  return all
    .filter((item) => {
      const { bond, latest } = item;
      return (
        matchesTab(item, query.tab, today) &&
        [bond.code, bond.name, bond.stockId, bond.stockName].some((text) => text.toLowerCase().includes(needle)) &&
        atMost(latest.close, query.priceMax) &&
        atMost(latest.premium, percent(query.premiumMax)) &&
        atMost(latest.deviation, percent(query.deviationMax)) &&
        atMost(yearsBetween(today, bond.maturityDate), query.yearsMax) &&
        (query.secured === null || bond.isSecured === (query.secured === 'yes'))
      );
    })
    .sort((a, b) => {
      const left = sortValue(a, query.sort);
      const right = sortValue(b, query.sort);
      if (left === right) return a.bond.code < b.bond.code ? -1 : 1;
      // 沒有值的一律排最後，不受排序方向影響
      if (left === null) return 1;
      if (right === null) return -1;
      return left < right ? -sign : sign;
    });
}
