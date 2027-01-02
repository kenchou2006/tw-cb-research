import { useMemo, useRef, useState } from 'hono/jsx/dom';
import { niceTicks } from '../lib/chart-scale';
import { formatNumber } from '../lib/format';
import { useMeta } from './page';

// 電腦與手機各畫一張，文字才不會跟著縮小；CSS 只顯示其中一張
const SIZES = [
  { name: 'wide', width: 1120, height: 340, left: 48, right: 88, top: 14, maxTicks: 6 },
  { name: 'phone', width: 354, height: 250, left: 34, right: 70, top: 12, maxTicks: 3 },
];
const BOTTOM = 28;
const LABEL_GAP = 34;

interface Props {
  label: string;
  /** 每個資料點的名稱，通常是日期 */
  labels: string[];
  /** 未指定時把 labels 當成日期，標示每個月的第一個交易日 */
  ticks?: { index: number; label: string }[];
  /** fact 是查得到的數字，model 是模型算的。null 的日子不畫點，線段直接連到下一個有值的日子。 */
  series: { name: string; values: (number | null)[]; color: 'fact' | 'model' | 'other' }[];
  /** 0 的那條線代表什麼；有指定時用模型的顏色畫粗一點並寫出名稱 */
  baseline?: string;
  /** 值為 null 時顯示的文字 */
  emptyText: string;
}

export function LineChart(props: Props) {
  return (
    <>
      {SIZES.map((size) => <Chart {...props} size={size} />)}
    </>
  );
}

function layout({ labels, series, baseline, ticks: givenTicks }: Props, { width, height, left, right, top, maxTicks }: (typeof SIZES)[number]) {
  const values = series.flatMap((item) => item.values).filter((value) => value !== null);
  // 有基準線時，範圍一定包含 0，才看得出離它多遠
  const shown = baseline ? [...values, 0] : values;
  const ticks = niceTicks(Math.min(...shown), Math.max(...shown));
  const low = ticks[0]!;
  const high = ticks.at(-1)!;

  // 每個月的第一個交易日
  const monthStarts = labels.flatMap((date, index) =>
    index > 0 && date.slice(0, 7) !== labels[index - 1]!.slice(0, 7)
      ? [{ index, label: date.slice(5, 7) === '01' ? `${date.slice(0, 4)} 年` : `${Number(date.slice(5, 7))} 月` }]
      : [],
  );

  const x = (index: number) => left + (index / Math.max(labels.length - 1, 1)) * (width - left - right);
  const y = (value: number) => top + ((high - value) / (high - low)) * (height - top - BOTTOM);
  const path = (points: (number | null)[]) =>
    points
      .flatMap((value, index) => (value === null ? [] : [`${x(index).toFixed(1)},${y(value).toFixed(1)}`]))
      .map((point, i) => `${i === 0 ? 'M' : 'L'}${point}`)
      .join('');
  const all = givenTicks ?? monthStarts;
  const every = Math.ceil(all.length / maxTicks);
  // 線的名稱直接寫在線尾，太近時往下錯開
  const ends = series
    .map((item) => ({ ...item, last: item.values.findLast((value) => value !== null) ?? null }))
    .filter((item) => item.last !== null)
    .map((item) => ({ ...item, at: y(item.last!) }))
    .sort((a, b) => a.at - b.at);
  ends.forEach((item, i) => {
    if (i > 0) item.at = Math.max(item.at, ends[i - 1]!.at + LABEL_GAP);
  });
  // 基準線的名稱也要留位置
  if (baseline && ends.length === 1) {
    const zero = y(0);
    const item = ends[0]!;
    if (item.at + LABEL_GAP > zero - 6 && item.at < zero + 22) item.at = item.last! >= 0 ? zero - 34 : zero + 26;
  }
  const overflow = (ends.at(-1)?.at ?? 0) + 18 - (height - BOTTOM);
  if (overflow > 0) for (const item of ends) item.at -= overflow;
  return {
    x,
    y,
    ends,
    yTicks: ticks,
    zero: low <= 0 && high >= 0 ? y(0) : null,
    xTicks: all.filter((_, i) => i % every === 0),
    lines: series.map((item) => ({ color: item.color, path: path(item.values) })).toReversed(),
  };
}

function Chart({ size, ...props }: Props & { size: (typeof SIZES)[number] }) {
  const { label, labels, series, emptyText, baseline } = props;
  const { name, width, height, left, right, top } = size;
  const { isDemo } = useMeta();
  // 移動游標時只有十字線和提示框會變，線不用重算
  const { x, y, ends, yTicks, xTicks, zero, lines } = useMemo(() => layout(props, size), [labels, series]);
  /** 提示框顯示的那一天 */
  const [shown, setShown] = useState<number | null>(null);
  const last = useRef(labels.length - 1);
  const show = (index: number) => {
    last.current = Math.max(0, Math.min(labels.length - 1, index));
    setShown(last.current);
  };
  const point = (event: PointerEvent) => {
    const box = (event.currentTarget as SVGElement).getBoundingClientRect();
    const at = ((event.clientX - box.left) / box.width) * width;
    show(Math.round(((at - left) / (width - left - right)) * (labels.length - 1)));
  };
  const cursor = shown === null ? null : x(shown);

  return (
    <div class={`line-chart ${name}`}>
      <div class="plot">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={`${label}。可用左右鍵逐點查看。`}
          tabindex={0}
          onPointerMove={point}
          // 手機點一下就顯示那一天，手指離開後留著；點別處才收起來
          onPointerDown={point}
          onPointerLeave={(event: PointerEvent) => event.pointerType === 'mouse' && setShown(null)}
          onFocus={() => setShown((current) => current ?? last.current)}
          onBlur={() => setShown(null)}
          onKeyDown={(event: KeyboardEvent) => {
            if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
            event.preventDefault();
            show(last.current! + (event.key === 'ArrowLeft' ? -1 : 1));
          }}
        >
          {isDemo && <text class="watermark" x={(left + width - right) / 2} y={height / 2 + 8} text-anchor="middle">虛構示範</text>}
          {yTicks.map((tick) => (
            <g>
              <line x1={left} x2={width - right} y1={y(tick)} y2={y(tick)} stroke="var(--rule)" />
              <text x={left - 8} y={y(tick)} dy="0.35em" text-anchor="end">{formatNumber(tick, Number.isInteger(tick) ? 0 : 1)}</text>
            </g>
          ))}
          {xTicks.map(({ index, label: tickLabel }) => <text x={x(index)} y={height - 8} text-anchor="middle">{tickLabel}</text>)}
          {baseline && zero !== null && (
            <>
              <line x1={left} x2={width - right} y1={zero} y2={zero} stroke="var(--model)" stroke-width="3" />
              <text class="end" x={width - right + 10} y={zero} dy="0.35em" font-weight="700" style="fill: var(--model-ink)">{baseline}</text>
            </>
          )}
          {lines.map(({ color, path }) => <path d={path} fill="none" stroke={`var(--${color})`} stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" />)}
          {ends.map((item) => (
            <text class="end" x={width - right + 10} y={item.at} style={`fill: var(--${item.color === 'model' ? 'model-ink' : item.color})`}>
              <tspan font-weight="700">{item.name}</tspan>
              <tspan x={width - right + 10} dy="1.25em">{formatNumber(item.last)}</tspan>
            </text>
          ))}
          {cursor !== null && <line x1={cursor} x2={cursor} y1={top} y2={height - BOTTOM} stroke="var(--ink-2)" />}
        </svg>
        <div class="tooltip" role="status" hidden={cursor === null} style={cursor === null ? '' : cursor < width / 2 ? `left: calc(${(cursor / width) * 100}% + 12px)` : `right: calc(${(1 - cursor / width) * 100}% + 12px)`}>
          {shown !== null && (
            <>
              <span>{labels[shown]}</span>
              {series.map((item) => (
                <div>
                  <i style={`background: var(--${item.color})`}></i>
                  <strong>{item.values[shown]?.toFixed(2) ?? emptyText}</strong>
                  <span>{item.name}</span>
                </div>
              ))}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
