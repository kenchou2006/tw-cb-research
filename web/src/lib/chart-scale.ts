/** 產生涵蓋資料範圍的整數刻度，間距為 1、2、5 的十的次方倍 */
export function niceTicks(min: number, max: number, target = 5): number[] {
  const span = max - min || Math.abs(max) || 1;
  const rough = span / target;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((factor) => factor * magnitude).find((candidate) => candidate >= rough)!;
  const first = Math.floor(min / step);
  const last = Math.max(Math.ceil(max / step), first + 1);
  return Array.from({ length: last - first + 1 }, (_, i) => Number(((first + i) * step).toPrecision(12)));
}
