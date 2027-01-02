import type { Market } from '../api';
import { activeNotice, idleOutcome } from '../lib/checks';
import { daysBetween } from '../lib/dates';
import { bondDeadlines, isNear, type DeadlineKind } from '../lib/deadlines';
import { EVENT_LABELS, formatNumber } from '../lib/format';
import { to } from '../lib/paths';
import { dayText, formatPerBond } from '../lib/payback';
import { DateTable, type DateRow } from './DateTable';
import { type Page, useSearch } from './page';

const PERIODS = { '30': '30 天內', '90': '90 天內', '365': '一年內' } as const;
type Kind = DeadlineKind | 'conversion_price_change' | 'listing' | 'delisting';
/** 沒有寫 kinds 的是全部 */
const SHOW: Record<string, { label: string; kinds?: Kind[] }> = {
  '': { label: '持有人要留意的', kinds: ['put', 'maturity', 'last_trading', 'last_conversion', 'redemption', 'suspension'] },
  put: { label: '賣回', kinds: ['put'] },
  maturity: { label: '到期', kinds: ['maturity'] },
  call: { label: '提前贖回', kinds: ['last_trading', 'last_conversion', 'redemption'] },
  suspension: { label: '停止轉換', kinds: ['suspension'] },
  price: { label: '轉換價調整', kinds: ['conversion_price_change'] },
  listing: { label: '上櫃和下櫃', kinds: ['listing', 'delisting'] },
  all: { label: '全部' },
};

export function Calendar({ meta: { dataDate: today, isDemo }, data: { bonds: all, events } }: Page<Market>) {
  const params = useSearch();
  const requested = params.get('days') ?? '';
  const days = Object.hasOwn(PERIODS, requested) ? Number(requested) : 90;
  const show = Object.hasOwn(SHOW, params.get('show') ?? '') ? (params.get('show') ?? '') : '';
  const { kinds } = SHOW[show]!;

  const byCode = Map.groupBy(events, ({ code }) => code);
  const deadlines = all.flatMap((summary) =>
    bondDeadlines(summary, byCode.get(summary.bond.code) ?? [], today).map((item): DateRow & { kind: Kind } => ({ ...item, note: item.idle, near: item.kind !== 'suspension' && isNear(item) })),
  );
  // 持有人不用處理，但查得到的事
  const others = events.flatMap(({ type, startDate, code, bondName, note }): (DateRow & { kind: Kind })[] =>
    startDate >= today && (type === 'conversion_price_change' || type === 'listing' || type === 'delisting')
      ? [{ kind: type, date: startDate, days: daysBetween(today, startDate), code, name: bondName, what: EVENT_LABELS[type], note, near: false }]
      : [],
  );
  const rows = [...deadlines, ...others]
    .filter(({ kind, days: left }) => left <= days && (!kinds || kinds.includes(kind)))
    .sort((a, b) => a.date.localeCompare(b.date) || a.code.localeCompare(b.code));
  const months = [...Map.groupBy(rows, ({ date }) => date.slice(0, 7))];

  const redeeming = all.flatMap((summary) => {
    const notice = activeNotice(byCode.get(summary.bond.code) ?? [], today);
    return notice ? [{ bond: summary.bond, latest: summary.latest, notice, loss: idleOutcome(summary, notice, notice.redemptionPrice, today).lossPerBond }] : [];
  });
  const day = (date: string | null) => (date === null ? '沒有資料' : dayText(date, today));

  const link = (changes: { days?: string; show?: string }) => {
    const next = { days: String(days), show, ...changes };
    const params = new URLSearchParams();
    if (next.days !== '90') params.set('days', next.days);
    if (next.show) params.set('show', next.show);
    return params.size > 0 ? `?${params}` : to('/calendar');
  };

  return (
    <>
      <section class="panel" aria-label="選擇日期和事項">
        <div class="switch-row">
          <span id="period">多久內</span>
          <ul class="switch" aria-labelledby="period">
            {Object.entries(PERIODS).map(([value, label]) => <li><a href={link({ days: value })} aria-current={value === String(days) ? 'true' : undefined}>{label}</a></li>)}
          </ul>
        </div>
        <div class="switch-row">
          <span id="show">事項</span>
          <ul class="switch" aria-labelledby="show">
            {Object.entries(SHOW).map(([value, { label }]) => <li><a href={link({ show: value })} aria-current={value === show ? 'true' : undefined}>{label}</a></li>)}
          </ul>
        </div>
      </section>

      {redeeming.length > 0 && (show === '' || show === 'call' || show === 'all') && (
        <section class="panel">
          <h2>公司正在提前贖回的債券</h2>
          <div class="scroll">
            <table class="stack">
              <thead><tr><th scope="col">債券</th><th scope="col">最後交易日</th><th scope="col">最後轉換日</th><th scope="col">贖回日</th><th scope="col" class="num">一張換成股票</th><th scope="col" class="num">一張被贖回</th><th scope="col">不處理會怎樣</th></tr></thead>
              <tbody>
                {redeeming.map(({ bond, latest, notice, loss }) => (
                  <tr>
                    <td data-label="債券"><a href={to(`/cb/${bond.code}`)}>{bond.name}</a></td>
                    <td data-label="最後交易日" class="dates">{day(notice.lastTradingDate)}</td>
                    <td data-label="最後轉換日" class="dates">{day(notice.lastConversionDate)}</td>
                    <td data-label="贖回日" class="dates">{day(notice.redemptionDate)}</td>
                    <td data-label="一張換成股票" class="num">{latest.conversionValue === null ? '算不出來' : formatPerBond(latest.conversionValue)}</td>
                    <td data-label="一張被贖回" class="num">{formatPerBond(notice.redemptionPrice)}</td>
                    <td data-label="不處理" class="nowrap">{loss === null ? '算不出差多少' : loss > 0 ? `一張約少拿 ${formatNumber(loss, 0)} 元` : '不會少拿'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p class="small muted after">換成股票的價值會跟著股價變動。買進後第二個營業日才完成交割，在最後交易日買進，可能已經來不及轉換。</p>
        </section>
      )}

      {months.length === 0 && <section class="panel"><p>這段時間沒有已知的日期。</p></section>}
      {
        months.map(([month, items]) => (
          <section class="panel">
            <h2>{month.slice(0, 4)} 年 {Number(month.slice(5))} 月</h2>
            <DateTable rows={items} today={today} noteLabel="說明" />
          </section>
        ))
      }
      {!isDemo && <p class="small muted after">贖回公告與停止轉換要逐檔查證，這裡可能不完整。</p>}
    </>
  );
}
