import { daysBetween } from './dates';
import { bondStatus, upcomingDeadlines, type Deadline } from './deadlines';
import { activeNotice } from './checks';
import type { StopKind } from './route';
import type { BondEvent, BondSummary } from './types';

/** 首頁的圖畫到幾天後 */
export const WINDOW_DAYS = 60;

export interface SoonBond {
  code: string;
  name: string;
  alert: string;
  idle: string;
  marks: { kind: StopKind; date: string; at: number }[];
  /** 停止轉換的期間，畫成虛線 */
  pause: { from: number; to: number } | null;
  /** 債券在這段期間內結束的位置；之後還會繼續時為 null */
  endsAt: number | null;
}

const at = (date: string, today: string) => Math.min(1, Math.max(0, daysBetween(today, date) / WINDOW_DAYS));

/** 兩站在圖上隔不到這麼多天就會疊在一起，只畫後面的贖回日；前面那天寫在右邊的文字裡 */
const OVERLAP_DAYS = 5;

const MARKS: Record<Deadline['kind'], StopKind> = {
  put: 'act',
  last_conversion: 'last',
  maturity: 'end',
  redemption: 'cut',
  last_trading: 'info',
  suspension: 'info',
};

/** 快到期限的債券，一檔一列，不因為有兩個期限就出現兩次 */
export function soonBonds(all: BondSummary[], events: BondEvent[], today: string): SoonBond[] {
  const deadlines = Map.groupBy(upcomingDeadlines(all, events, today), ({ code }) => code);
  return [...deadlines].map(([code, items]) => {
    const summary = all.find(({ bond }) => bond.code === code)!;
    const own = events.filter((event) => event.code === code);
    const status = bondStatus(summary, own, today)!;
    const notice = activeNotice(own, today);
    const pause = own.find(({ type, startDate, endDate }) => type === 'conversion_suspension' && (endDate ?? startDate) >= today);
    const hidden = ({ kind, date }: Deadline) => kind === 'last_conversion' && items.some((other) => other.kind === 'redemption' && daysBetween(date, other.date) < OVERLAP_DAYS);
    const end = notice ? notice.redemptionDate : summary.bond.maturityDate;
    return {
      code,
      name: summary.bond.name,
      alert: status.alert ?? '',
      idle: status.idle,
      marks: items.filter((item) => !hidden(item)).map(({ kind, date }) => ({ kind: MARKS[kind], date, at: at(date, today) })),
      pause: pause && pause.startDate <= items.at(-1)!.date ? { from: at(pause.startDate, today), to: at(pause.endDate ?? pause.startDate, today) } : null,
      endsAt: end !== null && daysBetween(today, end) <= WINDOW_DAYS ? at(end, today) : null,
    };
  });
}

/** 橫軸：每個月的 1 日與 15 日 */
export function windowTicks(today: string): { label: string; at: number }[] {
  const ticks: { label: string; at: number }[] = [];
  for (let day = 4; day <= WINDOW_DAYS; day++) {
    const date = new Date(Date.parse(`${today}T00:00:00Z`) + day * 86_400_000).toISOString().slice(0, 10);
    const dayOfMonth = Number(date.slice(8));
    if (dayOfMonth === 1 || dayOfMonth === 15) ticks.push({ label: `${Number(date.slice(5, 7))}/${dayOfMonth}`, at: day / WINDOW_DAYS });
  }
  return ticks;
}
