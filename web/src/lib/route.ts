import { activeNotice } from './checks';
import { daysBetween } from './dates';
import { bondDeadlines, shortDate } from './deadlines';
import { formatNumber } from './format';
import { formatPerBond } from './payback';
import type { BondEvent, BondSummary } from './types';

/**
 * 站的樣子固定代表一件事：
 * act 大圈，賣回日；end 實心圓，到期；cut 方塊，公司提前贖回；last 小圈快到時填黃，最後轉換日；info 小圈，知道就好。
 */
export type StopKind = 'start' | 'now' | 'act' | 'end' | 'cut' | 'last' | 'info';

export interface Stop {
  kind: StopKind;
  date: string;
  title: string;
  detail: string | null;
  /** 距離今天幾天；過去的為負值 */
  days: number;
}

/** 一檔債券從發行到拿回錢，由早到晚的每一站 */
export function routeOf(summary: BondSummary, events: BondEvent[], today: string): Stop[] {
  const { bond } = summary;
  const own = events.filter(({ code }) => code === bond.code);
  const stops: Omit<Stop, 'days'>[] = [{ kind: 'start', date: bond.issueDate, title: '發行', detail: null }];
  if (bond.delistedDate !== null) {
    stops.push({ kind: 'info', date: bond.delistedDate, title: '下櫃', detail: null });
  } else {
    const notice = activeNotice(own, today);
    if (notice) stops.push({ kind: 'info', date: notice.announcedDate, title: '公告提前贖回', detail: null });
    stops.push({ kind: 'now', date: today, title: '現在', detail: null });
    for (const item of bondDeadlines(summary, own, today)) {
      switch (item.kind) {
        case 'put':
          stops.push({ kind: 'act', date: item.date, title: '賣回日', detail: item.date === bond.nextPutDate && bond.nextPutPrice !== null ? `一張 ${formatPerBond(bond.nextPutPrice)}` : null });
          break;
        case 'maturity':
          stops.push({ kind: 'end', date: item.date, title: '到期日', detail: bond.maturityPrice === null ? null : `一張 ${formatPerBond(bond.maturityPrice)}` });
          break;
        case 'last_trading':
          stops.push({ kind: 'info', date: item.date, title: '最後交易日', detail: '之後不能在市場賣' });
          break;
        case 'last_conversion':
          stops.push({ kind: 'last', date: item.date, title: '最後轉換日', detail: '之後不能換成股票' });
          break;
        case 'suspension': {
          const end = own.find(({ type, startDate }) => type === 'conversion_suspension' && startDate === item.date)?.endDate;
          stops.push({ kind: 'info', date: item.date, title: item.what.startsWith('停止轉換的') ? '停止轉換結束' : '停止轉換', detail: end ? `到 ${shortDate(end)}` : null });
          break;
        }
      }
    }
    for (const event of own) {
      if (event.type === 'conversion_price_change' && event.startDate > today)
        stops.push({ kind: 'info', date: event.startDate, title: '轉換價調整', detail: event.note });
    }
    if (notice?.redemptionDate)
      stops.push({
        kind: 'cut',
        date: notice.redemptionDate,
        title: '贖回日',
        detail: notice.redemptionPrice === null ? null : `一張 ${formatNumber(notice.redemptionPrice * 1000, 0)} 元`,
      });
  }
  // 最後轉換日不在 bondDeadlines 時，贖回日會重複出現
  return stops
    .filter((stop, index) => stops.findIndex(({ date, title }) => date === stop.date && title === stop.title) === index)
    .map((stop) => ({ ...stop, days: daysBetween(today, stop.date) }))
    .sort((a, b) => a.date.localeCompare(b.date));
}
