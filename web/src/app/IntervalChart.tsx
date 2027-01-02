import { formatPercent } from '../lib/format';

interface Props {
  /** 偏離縮小的比例；low 與 high 是 95% 信賴區間，舊版本沒有時為 null */
  rows: { name: string; value: number; low: number | null; high: number | null }[];
}

export function IntervalChart({ rows }: Props) {
  // 以 0（沒縮小）到 1（全部消失）為範圍，超過時放大
  const all = rows.flatMap(({ value, low, high }) => [value, low ?? value, high ?? value]);
  const min = Math.min(0, ...all);
  const max = Math.max(1, ...all);
  const at = (value: number) => `${((value - min) / (max - min)) * 100}%`;

  return (
    <div class="intervals">
      <p class="axis" aria-hidden="true"><span style={{ left: at(0) }}>沒縮小</span><span style={{ left: at(0.5) }}>一半</span><span style={{ left: at(1) }}>全部消失</span></p>
      <ul>
        {
          rows.map(({ name, value, low, high }) => (
            <li>
              <span>{name}</span>
              <span class="track" aria-hidden="true">
                <i style={{ left: at(0) }} />
                <i style={{ left: at(0.5) }} />
                <i style={{ left: at(1) }} />
                {low !== null && high !== null && <em style={{ left: at(low), width: `calc(${at(high)} - ${at(low)})` }} />}
                <b style={{ left: at(value) }} />
              </span>
              <span class="num">
                {formatPercent(value, { digits: 0 })}
                {low !== null && high !== null && (
                  <small class="muted">
                    {formatPercent(low, { digits: 0 })} 至 {formatPercent(high, { digits: 0 })}
                  </small>
                )}
              </span>
            </li>
          ))
        }
      </ul>
      <p class="small muted">圓點是估計值，淺色是 95% 信賴區間，越長代表越不確定。</p>
    </div>
  );
}
