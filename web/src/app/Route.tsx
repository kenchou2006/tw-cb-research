import { dayText, spanText } from '../lib/payback';
import { PUT_DEADLINE_DAYS } from '../lib/deadlines';
import type { Stop, StopKind } from '../lib/route';
import { Mark } from './Mark';
import { cx } from './page';

interface Props {
  stops: Stop[];
  today: string;
}

export function Route({ stops, today }: Props) {
  const SHAPES = { act: 'ring', end: 'dot', cut: 'square', last: 'small', info: 'small', start: 'small', now: 'small' } as const satisfies Record<StopKind, string>;

  // 站距固定，不按比例；中間寫出相隔多久
  return (
    <ol class="route" style={{ '--stops': String(stops.length) }}>
      {
        stops.map((stop, index) => {
          const next = stops[index + 1];
          return (
            <li class={cx([stop.kind, { past: stop.days < 0 && next !== undefined && next.days <= 0 }])}>
              {stop.kind !== 'now' && <Mark shape={SHAPES[stop.kind]} due={(stop.kind === 'act' || stop.kind === 'last') && stop.days <= PUT_DEADLINE_DAYS} />}
              {next && next.days > 0 && <span class="gap">{spanText(next.days - Math.max(stop.days, 0))}</span>}
              <strong>{stop.title}</strong>
              <span class="date">{dayText(stop.date, today)}</span>
              {stop.detail && <span class="detail">{stop.detail}</span>}
            </li>
          );
        })
      }
    </ol>
  );
}
