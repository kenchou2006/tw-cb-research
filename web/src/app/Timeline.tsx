import { DEADLINE_DAYS, PUT_DEADLINE_DAYS } from '../lib/deadlines';
import { dayText, spanText } from '../lib/payback';
import type { Stop } from '../lib/route';
import { cx } from './page';

/** 快到了，而且持有人要自己處理的日子 */
const isSoon = ({ kind, title, days }: Stop) => days >= 0 && ((kind === 'act' && days <= PUT_DEADLINE_DAYS) || ((['last', 'end', 'cut'].includes(kind) || title === '最後交易日') && days <= DEADLINE_DAYS));

export const Timeline = ({ stops, today }: { stops: Stop[]; today: string }) => (
  <ol class="timeline" style={{ '--stops': String(stops.length) }}>
    {stops.map((stop) => {
      const soon = isSoon(stop);
      return (
        <li class={cx([stop.kind, { soon }])}>
          <strong>{stop.title}</strong>
          <span>{dayText(stop.date, today)}</span>
          {stop.days > 0 && <span class={soon ? 'near' : 'muted'}>還有 {spanText(stop.days)}</span>}
          {stop.detail && <span class="small muted">{stop.detail}</span>}
        </li>
      );
    })}
  </ol>
);
