import { niceTicks } from '../lib/chart-scale';
import { formatNumber, formatPercent } from '../lib/format';
import { useIsDemo } from './page';

interface Props {
  label: string;
  /** 由小到大；low 與 high 是波動度增減時的理論價 */
  points: { stockChange: number; price: number; low: number; high: number }[];
  market: number | null;
  selected: number;
}

export function ScenarioChart({ label, points, market, selected }: Props) {
  const isDemo = useIsDemo();
  const values = points.flatMap(({ price, low, high }) => [price, low, high]).concat(market ?? []);
  const ticks = niceTicks(Math.min(...values), Math.max(...values));
  const [min, max] = [ticks[0]!, ticks.at(-1)!];
  const [WIDTH, HEIGHT, LEFT, RIGHT, TOP, BOTTOM] = [520, 320, 44, 84, 14, 32];
  const first = points[0]!.stockChange;
  const span = points.at(-1)!.stockChange - first || 1;
  const x = (change: number) => LEFT + ((change - first) / span) * (WIDTH - LEFT - RIGHT);
  const y = (value: number) => TOP + ((max - value) / (max - min)) * (HEIGHT - TOP - BOTTOM);
  const pair = (change: number, value: number) => `${x(change).toFixed(1)},${y(value).toFixed(1)}`;
  const area = [...points.map((p) => pair(p.stockChange, p.high)), ...points.toReversed().map((p) => pair(p.stockChange, p.low))].join(' ');
  const chosen = points.find((point) => point.stockChange === selected);
  const last = points.at(-1)!;
  // 兩個線尾標籤太近時錯開
  const theoryAt = y(last.price);
  const marketAt = market === null ? null : Math.abs(y(market) - theoryAt) < 18 ? theoryAt + (y(market) >= theoryAt ? 18 : -18) : y(market);

  return (
    <svg class="scenario-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={label}>
      {isDemo && <text class="watermark" x={(LEFT + WIDTH - RIGHT) / 2} y={HEIGHT / 2} text-anchor="middle">虛構示範</text>}
      {
        ticks.map((tick) => (
          <g>
            <line x1={LEFT} x2={WIDTH - RIGHT} y1={y(tick)} y2={y(tick)} stroke="var(--rule)" />
            <text x={LEFT - 8} y={y(tick)} dy="0.35em" text-anchor="end">{formatNumber(tick, Number.isInteger(tick) ? 0 : 1)}</text>
          </g>
        ))
      }
      {
        points.map(({ stockChange }) => (
          <text x={x(stockChange)} y={HEIGHT - 10} text-anchor="middle">
            {stockChange === 0 ? '不變' : formatPercent(stockChange, { digits: 0, signed: true })}
          </text>
        ))
      }
      <polygon points={area} fill="var(--model-soft)" />
      <polyline points={points.map((p) => pair(p.stockChange, p.price)).join(' ')} fill="none" stroke="var(--model)" stroke-width="4" />
      {
        market !== null && (
          <line x1={LEFT} x2={WIDTH - RIGHT} y1={y(market)} y2={y(market)} stroke="var(--fact)" stroke-width="4" />
        )
      }
      <text class="end" x={WIDTH - RIGHT + 8} y={theoryAt} dy="0.35em" style="fill: var(--model-ink)">理論價</text>
      {marketAt !== null && <text class="end" x={WIDTH - RIGHT + 8} y={marketAt} dy="0.35em" style="fill: var(--fact)">市價</text>}
      {
        chosen && (
          <>
            <circle cx={x(chosen.stockChange)} cy={y(chosen.price)} r="8" fill="var(--ground)" stroke="var(--ink)" stroke-width="5" />
            <text class="end" x={x(chosen.stockChange) - 10} y={y(chosen.price) - 12} text-anchor={chosen === points[0] ? 'start' : 'end'} style="fill: var(--ink)">
              {formatNumber(chosen.price)}
            </text>
          </>
        )
      }
    </svg>
  );
}
