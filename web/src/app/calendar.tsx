import type { Market } from '../api';
import { daysBetween } from '../lib/dates';
import { bondDeadlines, daysLabel, isNear, weekday } from '../lib/deadlines';
import { EVENT_LABELS } from '../lib/format';
import { to } from '../lib/paths';
import { Mark } from './Mark';
import { type Page, useSearch } from './page';

export function Calendar({ meta: { dataDate: today, isDemo }, data: { bonds: all, events } }: Page<Market>) {
  const params = useSearch();
  const PERIODS = { '90': '90 天內', '365': '一年內' } as const;
  const requested = params.get('days') ?? '';
  const days = Object.hasOwn(PERIODS, requested) ? Number(requested) : 90;
  const everything = params.get('show') === 'all';

  interface Entry {
    date: string;
    code: string;
    name: string;
    what: string;
    note: string | null;
    shape: 'ring' | 'dot' | 'square' | 'small';
    due: boolean;
  }
  const SHAPES = { put: 'ring', last_conversion: 'small', maturity: 'dot', redemption: 'square', last_trading: 'small', suspension: 'small' } as const;

  const byCode = Map.groupBy(events, ({ code }) => code);
  const deadlines: Entry[] = all.flatMap((summary) =>
    bondDeadlines(summary, byCode.get(summary.bond.code) ?? [], today).map(({ date, code, name, what, idle, kind, days }) => ({ date, code, name, what, note: idle, shape: SHAPES[kind], due: (kind === 'put' || kind === 'last_conversion') && isNear({ kind, days }) })),
  );
  // 持有人不用處理，但查得到的事
  const others: Entry[] = events
    .filter(({ type, startDate }) => startDate >= today && (type === 'conversion_price_change' || type === 'listing' || type === 'delisting'))
    .map(({ startDate, code, bondName, type, note }) => ({ date: startDate, code, name: bondName, what: EVENT_LABELS[type], note, shape: 'small', due: false }));

  const entries = (everything ? [...deadlines, ...others] : deadlines)
    .filter(({ date }) => daysBetween(today, date) <= days)
    .sort((a, b) => a.date.localeCompare(b.date) || a.code.localeCompare(b.code));
  const months = [...Map.groupBy(entries, ({ date }) => date.slice(0, 7))].map(([month, items]) => ({
    year: month.slice(0, 4),
    month: Number(month.slice(5)),
    days: [...Map.groupBy(items, ({ date }) => date)],
  }));

  const link = (changes: { days?: string; show?: string }) => {
    const next = { days: String(days), show: everything ? 'all' : '', ...changes };
    const params = new URLSearchParams();
    if (next.days !== '90') params.set('days', next.days);
    if (next.show) params.set('show', next.show);
    return params.size > 0 ? `?${params}` : to('/calendar');
  };

  return (
    <>
      <div class="choose">
        <div class="switch-row">
          <span id="period">多久內</span>
          <ul class="switch" aria-labelledby="period">
            {Object.entries(PERIODS).map(([value, label]) => <li><a href={link({ days: value })} aria-current={value === String(days) ? 'true' : undefined}>{label}</a></li>)}
          </ul>
        </div>
        <div class="switch-row">
          <span id="show">列出</span>
          <ul class="switch" aria-labelledby="show">
            <li><a href={link({ show: '' })} aria-current={everything ? undefined : 'true'}>持有人要留意的</a></li>
            <li><a href={link({ show: 'all' })} aria-current={everything ? 'true' : undefined}>全部事件</a></li>
          </ul>
        </div>
      </div>

      {months.length === 0 && <p class="lead">這段時間沒有已知的日期。</p>}
      {
        months.map(({ year, month, days }) => (
          <section class="month">
            <h2><b>{month}</b> 月 <small>{year}</small></h2>
            <ol>
              {days.map(([date, items]) => (
                <li>
                  <p class="day"><b>{Number(date.slice(8))}</b><span>週{weekday(date)}<br />{daysLabel(daysBetween(today, date))}</span></p>
                  <ul>
                    {items.map(({ code, name, what, note, shape, due }) => (
                      <li>
                        <Mark shape={shape} due={due} />
                        <p><a href={to(`/cb/${code}`)}>{name}</a>　{what}{note && <span class="muted">{note}</span>}</p>
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ol>
          </section>
        ))
      }
      <p class="small muted">大圈是賣回日，實心圓是到期日，方塊是公司贖回日，小圈是其他日子。填黃色的快到了，要自己處理。{!isDemo && '贖回公告與停止轉換要逐檔查證，這裡可能不完整。'}</p>
    </>
  );
}
