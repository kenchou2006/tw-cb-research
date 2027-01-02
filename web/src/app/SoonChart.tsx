import { windowTicks, WINDOW_DAYS, type SoonBond } from '../lib/soon';
import { Mark } from './Mark';
import { to } from '../lib/paths';

interface Props {
  bonds: SoonBond[];
  today: string;
}

export function SoonChart({ bonds, today }: Props) {
  const ticks = windowTicks(today);
  const left = (at: number) => ({ left: `${(at * 100).toFixed(2)}%` });
  const SHAPES = { act: 'ring', end: 'dot', info: 'small' } as const;
  const short = (date: string) => `${Number(date.slice(5, 7))}/${Number(date.slice(8))}`;

  return (
    <div class="soon">
      <div class="axis" aria-hidden="true">
        <span></span>
        <p>
          <span style={left(0)}>現在</span>
          {ticks.map((tick) => <span style={left(tick.at)}>{tick.label}</span>)}
        </p>
      </div>
      <ul>
        {
          bonds.map((bond) => (
            <li>
              <h3><a href={to(`/cb/${bond.code}`)}>{bond.name}</a></h3>
              <div class="track" aria-hidden="true">
                {ticks.map((tick) => <span class="tick" style={left(tick.at)} />)}
                <span class="line" style={{ width: `${(bond.endsAt ?? 1) * 100}%` }} />
                {bond.pause && <span class="pause" style={{ ...left(bond.pause.from), width: `${Math.max(bond.pause.to - bond.pause.from, 0.02) * 100}%` }} />}
                {bond.marks.map((mark) => (
                  <span class="stop" style={left(mark.at)}>
                    <Mark shape={SHAPES[mark.kind]} due />
                    <b>{short(mark.date)}</b>
                  </span>
                ))}
              </div>
              <p class="what">
                <strong>{bond.alert}</strong>
                <span>{bond.idle}</span>
              </p>
            </li>
          ))
        }
      </ul>
      <p class="small muted">橫線從現在畫到 {WINDOW_DAYS} 天後。黃圈要自己處理，實心圓是到期，虛線是停止轉換的期間。</p>
    </div>
  );
}
