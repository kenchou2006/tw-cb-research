import type { Market } from '../api';
import { DEADLINE_DAYS, PUT_DEADLINE_DAYS, upcomingDeadlines } from '../lib/deadlines';
import { applyListQuery, parseListQuery, TABS, type Tab } from '../lib/list-query';
import { to } from '../lib/paths';
import { dayText } from '../lib/payback';
import { type Page } from './page';

export function Home({ meta, data: { bonds: all, events } }: Page<Market>) {
  const today = meta.dataDate;
  const deadlines = upcomingDeadlines(all, events, today);

  const everything = parseListQuery(new URLSearchParams()).query;
  const count = (tab: Tab) => applyListQuery(all, { ...everything, tab }, today).length;

  return (
    <>
      <section class="section">
        <h2>最近的期限</h2>
        {deadlines.length === 0 ? (
          <p>最近沒有已知的期限。</p>
        ) : (
          <table>
            <thead><tr><th scope="col">日期</th><th scope="col">債券</th><th scope="col">事項</th><th scope="col" class="num">還有</th></tr></thead>
            <tbody>
              {deadlines.map(({ code, name, date, days, what }) => (
                <tr><td class="dates">{dayText(date, today)}</td><td class="nowrap"><a href={to(`/cb/${code}`)}>{name}</a></td><td>{what}</td><td class="num">{days} 天</td></tr>
              ))}
            </tbody>
          </table>
        )}
        <p class="small muted after">
          賣回要自己申請，公司不會自動還錢。公司公告提前贖回後，放著不管可能少拿很多。賣回日 {PUT_DEADLINE_DAYS} 天前列出，其他期限 {DEADLINE_DAYS} 天前列出。CBAS（可轉債選擇權）的期限通常更早，要看自己的契約。
          {!meta.isDemo && '贖回公告與停止轉換要逐檔查證，這裡可能不完整。'}
        </p>
      </section>

      <section class="section">
        <h2>債券列表</h2>
        <ul class="groups">
          {(['all', 'put', 'maturing', 'new'] as const).map((tab) => (
            <li><a href={tab === 'all' ? to('/bonds') : to(`/bonds?tab=${tab}`)}>{tab === 'all' ? '全部' : TABS[tab].label}</a>（{count(tab)}）</li>
          ))}
        </ul>
      </section>
    </>
  );
}
