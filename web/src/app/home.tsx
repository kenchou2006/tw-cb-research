import type { Market } from '../api';
import { DEADLINE_DAYS, PUT_DEADLINE_DAYS } from '../lib/deadlines';
import { applyListQuery, parseListQuery, TABS, type Tab } from '../lib/list-query';
import { soonBonds } from '../lib/soon';
import { to } from '../lib/paths';
import { SoonChart } from './SoonChart';
import { type Page } from './page';

export function Home({ meta, data: { bonds: all, events } }: Page<Market>) {
  const today = meta.dataDate;
  const soon = soonBonds(all, events, today);

  const everything = parseListQuery(new URLSearchParams()).query;
  const count = (tab: Tab) => applyListQuery(all, { ...everything, tab }, today).length;
  const groups = (['put', 'maturing', 'new', 'all'] as const).map((tab) => ({
    href: tab === 'all' ? to('/bonds') : to(`/bonds?tab=${tab}`),
    label: tab === 'all' ? '全部還在流通的' : TABS[tab].label,
    count: count(tab),
  }));

  return (
    <>
      <section class="section">
        <h2>{soon.length === 0 ? '最近沒有已知的期限' : `最近有 ${soon.length} 檔要留意`}</h2>
        {soon.length > 0 && <SoonChart bonds={soon} today={today} />}
        <p class="small muted">
          賣回日 {PUT_DEADLINE_DAYS} 天前列出，其他期限 {DEADLINE_DAYS} 天前列出。如果你持有的是 CBAS（可轉債選擇權），期限通常更早，要看自己的契約。
          {!meta.isDemo && '贖回公告與停止轉換要逐檔查證，這裡可能不完整。'}
        </p>
      </section>

      <section class="section">
        <h2>不知道名稱，從這裡找</h2>
        <ul class="groups">
          {groups.map(({ href, label, count }) => <li><a href={href}>{label}</a><span>{count} 檔</span></li>)}
          <li><a href={to('/calendar')}>照日期看</a><span>哪天有什麼事</span></li>
        </ul>
      </section>
    </>
  );
}
