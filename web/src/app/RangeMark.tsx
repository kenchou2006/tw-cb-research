import { niceTicks } from '../lib/chart-scale';
import { formatNumber } from '../lib/format';
import { cx } from './page';

interface Props {
  low: number;
  high: number;
  /** 目前假設下的理論價 */
  base: number | null;
  market: number | null;
}

export function RangeMark({ low, high, base, market }: Props) {
  const values = [low, high, ...(market === null ? [] : [market])];
  const ticks = niceTicks(Math.min(...values) - 0.5, Math.max(...values) + 0.5, 4);
  const [min, max] = [ticks[0]!, ticks.at(-1)!];
  const at = (value: number) => `${((value - min) / (max - min)) * 100}%`;
  // 標籤太靠邊時往內側對齊
  const side = (value: number) => ((value - min) / (max - min) > 0.8 ? 'end' : (value - min) / (max - min) < 0.2 ? 'start' : 'middle');

  return (
    <div class="range" role="img" aria-label={`理論價的範圍是 ${formatNumber(low)} 到 ${formatNumber(high)}${market === null ? '' : `，市價是 ${formatNumber(market)}`}`}>
      <p class={cx(['label', 'theory', side((low + high) / 2)])} style={{ left: at((low + high) / 2) }}>理論價 {formatNumber(low)} 到 {formatNumber(high)}</p>
      <div class="track">
        <i class="band" style={{ left: at(low), width: `calc(${at(high)} - ${at(low)})` }}></i>
        {base !== null && <i class="base" style={{ left: at(base) }}></i>}
        {market !== null && <i class="market" style={{ left: at(market) }}></i>}
      </div>
      {market !== null && <p class={cx(['label', 'price', side(market)])} style={{ left: at(market) }}>市價 {formatNumber(market)}</p>}
      <div class="ticks" aria-hidden="true">{ticks.map((tick) => <span style={{ left: at(tick) }}>{formatNumber(tick, Number.isInteger(tick) ? 0 : 1)}</span>)}</div>
    </div>
  );
}
