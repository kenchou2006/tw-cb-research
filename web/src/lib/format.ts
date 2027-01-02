import type { ConvergenceGroup, ConversionPriceChange, DailyMetric, EventType, ModelVersion } from './types';

export const EMPTY = '—';

export function formatNumber(value: number | null, digits = 2): string {
  if (value === null) return EMPTY;
  return value.toLocaleString('zh-TW', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
    signDisplay: 'negative', // 不顯示 -0.00
  });
}

export function formatPercent(value: number | null, { digits = 1, signed = false } = {}): string {
  if (value === null) return EMPTY;
  return value.toLocaleString('zh-TW', {
    style: 'percent',
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
    signDisplay: signed ? 'exceptZero' : 'negative',
  });
}

/** 偏誤本身是百分比，所以貢獻與增減以百分點表示 */
export function formatPoints(value: number): string {
  const text = (value * 100).toLocaleString('zh-TW', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
    signDisplay: 'exceptZero',
  });
  return `${text} 個百分點`;
}

/** 可轉債市價。「無成交」是有行情但當天沒人買賣，「無資料」是沒有行情 */
export function formatBondPrice(day: DailyMetric): string {
  if (day.close !== null) return formatNumber(day.close);
  return day.volume === null ? '無資料' : '無成交';
}

/** 漲跌直接寫成字，不靠紅綠分辨 */
export function formatChange(value: number): string {
  const text = formatPercent(Math.abs(value));
  return text === formatPercent(0) ? '沒有漲跌' : `${value > 0 ? '漲' : '跌'} ${text}`;
}

/** 股票變動 1% 時，可轉債跟著漲或跌多少 */
export const formatMove = (change: number): string => `${change < 0 ? '跌' : '漲'} ${formatNumber(Math.abs(change))}%`;

/** 以億元表示 */
export function formatHundredMillion(amount: number | null): string {
  if (amount === null) return EMPTY;
  return `${formatNumber(amount / 1e8, 1)} 億元`;
}

export const EVENT_LABELS: Record<EventType, string> = {
  listing: '上櫃',
  put: '賣回',
  maturity: '到期',
  conversion_price_change: '轉換價調整',
  conversion_suspension: '停止轉換',
  call: '贖回',
  delisting: '下櫃',
};

export const REASON_LABELS: Record<ConversionPriceChange['reason'], string> = {
  issue: '發行',
  dividend: '除權息',
  capital_change: '股本變動',
  reset: '重設',
  other: '其他',
};

export const GROUP_LABELS: Record<ConvergenceGroup, string> = {
  all: '全部',
  liquid: '流動性較高',
  illiquid: '流動性較低',
  low_spread: '信用利差較低',
  high_spread: '信用利差較高',
  stable: '偏誤方向穩定',
  unstable: '偏誤方向不穩定',
};

export const MODEL_LABELS: Record<ModelVersion['kind'], string> = {
  valuation: '評價模型',
  deviation: '偏誤模型',
  study: '研究估計',
};
