import { activeNotice, idleOutcome, UNITS_PER_BOND, type CallNotice } from './checks';
import { daysBetween } from './dates';
import { formatNumber } from './format';
import type { BondEvent, BondSummary } from './types';

/** 首頁列出幾天內的期限 */
export const DEADLINE_DAYS = 30;
/** 賣回通常要在賣回日之前申請，公司約 40 天前寄通知，所以提早列出 */
export const PUT_DEADLINE_DAYS = 60;

export type DeadlineKind = 'put' | 'maturity' | 'last_trading' | 'last_conversion' | 'redemption' | 'suspension';

export interface Deadline {
  code: string;
  name: string;
  kind: DeadlineKind;
  date: string;
  days: number;
  /** 會發生什麼事 */
  what: string;
  /** 什麼都不做會怎樣 */
  idle: string;
  /** 公司已公告贖回 */
  called: boolean;
}

/** 2027-01-08 寫成「1 月 8 日」 */
export const shortDate = (date: string) => `${Number(date.slice(5, 7))} 月 ${Number(date.slice(8))} 日`;
export const weekday = (date: string) => '日一二三四五六'[new Date(`${date}T00:00:00Z`).getUTCDay()]!;
export const daysLabel = (days: number) => (days === 0 ? '今天' : `${days} 天後`);

export const isNear = ({ kind, days }: Pick<Deadline, 'kind' | 'days'>) => days <= (kind === 'put' ? PUT_DEADLINE_DAYS : DEADLINE_DAYS);

/** 每張少拿的金額，只有正值才寫 */
function lossText(loss: number | null): string {
  return loss !== null && loss > 0 ? `，依目前股價每張約少拿 ${formatNumber(loss, 0)} 元` : '';
}

/**
 * 一檔債券還沒過的期限，由近到遠。
 * 只列持有人需要留意的日子；轉換價調整、上櫃等事件留在行事曆。
 */
export function bondDeadlines(summary: BondSummary, events: BondEvent[], today: string): Deadline[] {
  const { bond, latest } = summary;
  if (bond.delistedDate !== null) return [];
  const own = events.filter(({ code }) => code === bond.code);
  const notice = activeNotice(own, today);
  const items: Omit<Deadline, 'code' | 'name' | 'days' | 'called'>[] = [];

  if (notice) items.push(...callDeadlines(summary, notice, today));
  // 贖回日以後，原本的賣回與到期不會發生
  const ended = (date: string) => notice !== null && (notice.redemptionDate === null || notice.redemptionDate <= date);

  for (const { type, startDate, endDate } of own) {
    if (type === 'put' && startDate >= today && !ended(startDate)) {
      const price = startDate === bond.nextPutDate ? bond.nextPutPrice : null;
      items.push({
        kind: 'put',
        date: startDate,
        what: price === null ? '賣回日' : `賣回日，一張拿回 ${formatNumber(price * UNITS_PER_BOND, 0)} 元`,
        idle: '公司不會自動還錢，要自己在期限內申請賣回。',
      });
    }
    if (type === 'maturity' && startDate >= today && !ended(startDate)) {
      const convertible = bond.conversionEndDate === startDate;
      const loss =
        convertible && bond.maturityPrice !== null && latest.conversionValue !== null
          ? (latest.conversionValue - bond.maturityPrice) * UNITS_PER_BOND
          : null;
      items.push({
        kind: 'maturity',
        date: startDate,
        what: convertible ? '到期，也是最後轉換日' : '到期',
        idle: `${bond.maturityPrice === null ? '公司依發行條件還本' : `公司還本，一張拿回 ${formatNumber(bond.maturityPrice * UNITS_PER_BOND, 0)} 元`}${lossText(loss)}。`,
      });
    }
    if (type === 'conversion_suspension' && (endDate ?? startDate) >= today) {
      const started = startDate < today;
      items.push({
        kind: 'suspension',
        date: started ? (endDate ?? startDate) : startDate,
        what: started ? '停止轉換的最後一天' : endDate ? `停止轉換，到 ${shortDate(endDate)}` : '停止轉換',
        idle: '這段期間不能申請轉換。',
      });
    }
  }

  return items
    .map((item) => ({
      ...item,
      code: bond.code,
      name: bond.name,
      days: daysBetween(today, item.date),
      called: notice !== null,
    }))
    .sort((a, b) => a.date.localeCompare(b.date));
}

function callDeadlines(summary: BondSummary, notice: CallNotice, today: string) {
  const { lossPerBond } = idleOutcome(summary, notice, notice.redemptionPrice, today);
  const price = notice.redemptionPrice === null ? '公司公告的贖回價' : ` ${formatNumber(notice.redemptionPrice * UNITS_PER_BOND, 0)} 元`;
  const items: Omit<Deadline, 'code' | 'name' | 'days' | 'called'>[] = [];
  if (notice.lastTradingDate !== null && notice.lastTradingDate >= today) {
    items.push({ kind: 'last_trading', date: notice.lastTradingDate, what: '最後交易日', idle: '之後不能在市場賣出，只剩轉換，或等公司贖回。' });
  }
  if (notice.lastConversionDate !== null && notice.lastConversionDate >= today) {
    items.push({
      kind: 'last_conversion',
      date: notice.lastConversionDate,
      what: '最後轉換日',
      idle: `什麼都不做，一張會以${price}被贖回${lossText(lossPerBond)}。`,
    });
  } else if (notice.redemptionDate !== null) {
    items.push({ kind: 'redemption', date: notice.redemptionDate, what: '贖回日', idle: `一張會以${price}被贖回。` });
  }
  return items;
}

/** 所有債券快到的期限，由近到遠 */
export function upcomingDeadlines(all: BondSummary[], events: BondEvent[], today: string): Deadline[] {
  const byCode = Map.groupBy(events, ({ code }) => code);
  return all
    .flatMap((summary) => bondDeadlines(summary, byCode.get(summary.bond.code) ?? [], today))
    .filter(isNear)
    .sort((a, b) => a.date.localeCompare(b.date) || a.code.localeCompare(b.code));
}

export interface BondStatus {
  /** 沒有近期期限時為 null，頁面不顯示提醒 */
  alert: string | null;
  now: string;
  who: string;
  idle: string;
}

function alertText({ kind, date, what }: Deadline): string {
  if (kind === 'put') return `${shortDate(date)}是賣回日，要在這之前申請`;
  if (kind === 'suspension') return what.startsWith('停止轉換的') ? `停止轉換中，${shortDate(date)}是最後一天` : `${shortDate(date)}起停止轉換`;
  return `${shortDate(date)}${what}`;
}

/** 個別頁最上面的四件事；只描述事實，不建議買賣 */
export function bondStatus(summary: BondSummary, events: BondEvent[], today: string): BondStatus | null {
  const { bond } = summary;
  if (bond.delistedDate !== null) return null;
  const deadlines = bondDeadlines(summary, events, today);
  const notice = activeNotice(
    events.filter(({ code }) => code === bond.code),
    today,
  );
  const canConvert = bond.conversionStartDate === null || bond.conversionStartDate <= today;

  if (notice) {
    // 少拿多少錢寫在最後轉換日那一項，比最後交易日重要
    const main = deadlines.find(({ kind }) => kind === 'last_conversion') ?? deadlines.find(({ kind }) => kind === 'redemption');
    const options = [
      notice.lastTradingDate !== null && notice.lastTradingDate >= today ? `在 ${shortDate(notice.lastTradingDate)}前賣出` : null,
      notice.lastConversionDate !== null && notice.lastConversionDate >= today
        ? `在 ${shortDate(notice.lastConversionDate)}前申請轉換成股票`
        : null,
    ].filter((text) => text !== null);
    return {
      alert: main ? `贖回中。${main.what}是 ${shortDate(main.date)}，${main.days === 0 ? '就是今天' : `還有 ${main.days} 天`}` : '贖回中',
      now: `公司在 ${notice.announcedDate} 公告贖回，${notice.redemptionDate ? `贖回日是 ${notice.redemptionDate}` : '贖回日還沒有資料'}。`,
      who: `公司有權贖回。${options.length > 0 ? `持有人可以${options.join('，或')}。` : ''}`,
      idle: main?.idle ?? '會被公司贖回。',
    };
  }

  const next = deadlines[0];
  const near = next !== undefined && isNear(next);
  const who: Partial<Record<DeadlineKind, string>> = {
    put: `持有人可以申請賣回，${canConvert ? '也可以轉換、賣出或繼續持有' : '也可以賣出或繼續持有'}。`,
    maturity: '持有人可以在最後轉換日前轉換或賣出，也可以等公司還本。',
    suspension: '停止轉換時，持有人只能繼續持有或在市場賣出。',
  };
  return {
    alert: near ? `${alertText(next)}，${next.days === 0 ? '就是今天' : `還有 ${next.days} 天`}` : null,
    now: next ? `下一個期限是 ${next.date}（${daysLabel(next.days)}）：${next.what}。` : '目前沒有已知的期限。',
    who: !canConvert
      ? `轉換從 ${bond.conversionStartDate} 開始，現在還不能換成股票。`
      : near
        ? who[next.kind]!
        : '持有人可以轉換、賣出或繼續持有。',
    idle: next ? `${near ? '' : '目前不用處理，但公司之後可能公告贖回。到了這天：'}${next.idle}` : '目前不用處理，但公司之後可能公告贖回。',
  };
}

/** 行情超過這麼多天沒有更新就提醒；週末與一般連假不會觸發 */
export const STALE_DAYS = 5;

export function staleDays(dataDate: string, today: string): number | null {
  const days = daysBetween(dataDate, today);
  return days > STALE_DAYS ? days : null;
}

/** 臺灣的今天 */
export const taipeiToday = (now = new Date()) => new Date(now.getTime() + 8 * 3_600_000).toISOString().slice(0, 10);
