import type { Market } from '../api';
import { DEADLINE_DAYS, PUT_DEADLINE_DAYS, upcomingDeadlines } from '../lib/deadlines';
import { applyListQuery, parseListQuery, QUOTE_TABS, TABS, type Tab } from '../lib/list-query';
import { to } from '../lib/paths';
import { DateTable } from './DateTable';
import { type Page } from './page';

export function Home({ meta, data: { bonds: all, events } }: Page<Market>) {
  const today = meta.dataDate;
  const deadlines = upcomingDeadlines(all, events, today);
  const bonds = new Set(deadlines.map(({ code }) => code)).size;

  const everything = parseListQuery(new URLSearchParams()).query;
  const groups = (Object.keys(TABS) as Tab[])
    .filter((tab) => meta.hasBondQuotes || !QUOTE_TABS.includes(tab))
    .map((tab) => ({
      // 有些分類只在特定的檢視裡看得到
      href: tab === 'all' ? to('/bonds') : to(`/bonds?${tab === 'low-premium' ? 'view=convert&' : tab === 'below-model' ? 'view=theory&' : ''}tab=${tab}`),
      label: tab === 'all' ? '全部還在流通的' : TABS[tab].label,
      count: applyListQuery(all, { ...everything, tab }, today).length,
    }));

  return (
    <>
      <section class="panel">
        <h2>最近的期限{deadlines.length > 0 && `：${bonds} 檔，${deadlines.length} 個日期`}</h2>
        {deadlines.length === 0 ? (
          <p>最近沒有已知的期限。</p>
        ) : (
          <DateTable today={today} noteLabel="不處理會怎樣" rows={deadlines.map((item) => ({ ...item, note: item.idle, near: item.days <= DEADLINE_DAYS && item.kind !== 'suspension' }))} />
        )}
        <p class="after"><a href={to('/calendar')}>看之後的所有日期</a></p>
        <p class="small muted">
          賣回日 {PUT_DEADLINE_DAYS} 天前列出，其他期限 {DEADLINE_DAYS} 天前列出。如果你持有的是 CBAS（可轉債選擇權），期限通常更早，要看自己的契約。
          {!meta.isDemo && '贖回公告與停止轉換要逐檔查證，這裡可能不完整。'}
        </p>
      </section>

      <section class="panel">
        <h2>分類查看</h2>
        <ul class="groups">
          {groups.map(({ href, label, count }) => <li><a href={href}>{label}</a><span class="num">{count} 檔</span></li>)}
        </ul>
      </section>
    </>
  );
}
