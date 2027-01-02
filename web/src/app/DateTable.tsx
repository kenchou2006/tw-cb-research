import { weekday } from '../lib/deadlines';
import { to } from '../lib/paths';
import { dayText } from '../lib/payback';
import { cx } from './page';

export interface DateRow {
  date: string;
  days: number;
  code: string;
  name: string;
  what: string;
  /** 不處理會怎樣，或事件的補充說明 */
  note: string | null;
  /** 快到了，而且要自己處理 */
  near: boolean;
}

/** 哪一天、哪一檔、有什麼事。首頁和日期表用同一種表 */
export const DateTable = ({ rows, today, noteLabel }: { rows: DateRow[]; today: string; noteLabel: string }) => (
  <table class="date-table">
    <thead><tr><th scope="col">日期</th><th scope="col" class="num">還有</th><th scope="col">債券</th><th scope="col">事項</th><th scope="col">{noteLabel}</th></tr></thead>
    <tbody>
      {rows.map(({ date, days, code, name, what, note, near }) => (
        <tr>
          <td class="date dates">{dayText(date, today)}（{weekday(date)}）</td>
          <td class={cx(['left num', { near }])}>{days === 0 ? '今天' : `${days} 天`}</td>
          <td class="name"><a href={to(`/cb/${code}`)}>{name}</a></td>
          <td class="what">{what}</td>
          <td class="note">{note}</td>
        </tr>
      ))}
    </tbody>
  </table>
);
