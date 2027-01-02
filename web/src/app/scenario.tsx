import { formatNumber, formatPercent } from '../lib/format';
import type { BondDetail } from '../api';
import type { ScenarioGrid } from '../lib/types';
import { BondHeader } from './BondHeader';
import { DemoTag } from './DemoTag';
import { ScenarioChart } from './ScenarioChart';
import { loadBond, loadBondPart, type Page, useSearch, useTitle } from './page';

interface Props extends Page<BondDetail> {
  grid: ScenarioGrid | null;
}

export const loadScenario = async () => {
  const [detail, grid] = await Promise.all([loadBond(), loadBondPart<ScenarioGrid | null>('scenarios')]);
  return { ...detail, grid };
};

export function Scenario({ data: summary, grid }: Props) {
  const { bond, latest } = summary;
  const search = useSearch();
  useTitle(`${bond.name}改變假設`);
  const points = grid?.points ?? [];

  const unique = (values: number[]) => [...new Set(values)].sort((a, b) => a - b);
  const stockChanges = unique(points.map((point) => point.stockChange));
  const volatilityChanges = unique(points.map((point) => point.volatilityChange));
  const spreadChanges = unique(points.map((point) => point.creditSpreadChange));

  // 不在情境清單裡的值一律當成 0（維持現況）
  const pick = (name: string, options: number[]) => {
    const raw = search.get(name);
    return options.find((option) => String(option) === raw) ?? 0;
  };
  const stock = pick('stock', stockChanges);
  const volatility = pick('volatility', volatilityChanges);
  const spread = pick('spread', spreadChanges);

  const find = (stockChange: number, volatilityChange: number, creditSpreadChange: number) =>
    points.find(
      (point) =>
        point.stockChange === stockChange &&
        point.volatilityChange === volatilityChange &&
        point.creditSpreadChange === creditSpreadChange,
    )?.theoreticalPrice ?? null;
  const base = find(0, 0, 0);
  const selected = find(stock, volatility, spread);

  const change = (value: number, unit: string) =>
    value === 0 ? '不變' : `${value > 0 ? '+' : '−'}${formatNumber(Math.abs(value) * 100, 0)}${unit}`;

  const linkWith = (changes: Record<string, number>) => {
    const params = new URLSearchParams();
    for (const [name, value] of Object.entries({ stock, volatility, spread, ...changes })) if (value !== 0) params.set(name, String(value));
    const text = params.toString();
    return text ? `?${text}` : location.pathname;
  };
  const groups = [
    { name: 'stock', label: '股價', help: '從現在漲或跌多少', options: stockChanges, current: stock, unit: '%' },
    { name: 'volatility', label: '波動度', help: '股價起伏有多大', options: volatilityChanges, current: volatility, unit: ' 點' },
    { name: 'spread', label: '信用利差', help: '公司借錢要多付的利率', options: spreadChanges, current: spread, unit: ' 點' },
  ];
  // 圖上的淺色範圍：同一個股價下，波動度最低與最高的理論價
  const curve = stockChanges.flatMap((stockChange) => {
    const price = find(stockChange, volatility, spread);
    const prices = volatilityChanges.flatMap((value) => find(stockChange, value, spread) ?? []);
    return price === null ? [] : [{ stockChange, price, low: Math.min(...prices), high: Math.max(...prices) }];
  });
  const described = [
    stock !== 0 && `股價${stock > 0 ? '漲' : '跌'} ${formatNumber(Math.abs(stock) * 100, 0)}%`,
    volatility !== 0 && `波動度${change(volatility, ' 點')}`,
    spread !== 0 && `信用利差${change(spread, ' 點')}`,
  ].filter(Boolean);
  const headline =
    base === null || selected === null
      ? ''
      : described.length === 0
        ? `目前的理論價是 ${formatNumber(base)}`
        : `${described.join('、')}，理論價從 ${formatNumber(base)} 變成 ${formatNumber(selected)}`;

  return (
    <>
      <BondHeader bond={bond} current="scenario" />

      {
        !grid || base === null || selected === null ? (
          <section class="panel"><p>{bond.delistedDate ? '已經下櫃的債券不能試算。' : '這檔債券還沒有理論價，不能試算。'}</p></section>
        ) : (
          <>
          <section class="panel try">
            <div>
              {groups.map(({ name, label, help, options, current, unit }) => (
                <div class="group">
                  <p id={`label-${name}`}><strong>{label}</strong> <span class="muted">{help}</span></p>
                  <ul class="options" aria-labelledby={`label-${name}`}>
                    {options.map((value) => (
                      <li>
                        <a href={linkWith({ [name]: value })} aria-current={value === current ? 'true' : undefined}>{change(value, unit)}</a>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
              <p class="small muted">「點」是百分點。{described.length > 0 && <a href={location.pathname}>全部改回不變</a>}</p>
            </div>
            <div>
              <h2>{headline}<DemoTag /></h2>
              <p>
                {described.length > 0 && `變動 ${formatPercent(selected / base - 1, { signed: true })}。`}
                {stock !== 0 && latest.stockClose !== null && `股價從 ${formatNumber(latest.stockClose)} 元變成 ${formatNumber(latest.stockClose * (1 + stock))} 元。`}
              </p>
              <ScenarioChart label={`${bond.name}在不同股價下的理論價`} points={curve} market={latest.close} selected={stock} />
              <p class="small muted">橫軸是股價變動，直軸是每 100 元面額的價格。灰色範圍是波動度增減 5 點，灰線是市價。</p>
              <p class="small muted after">數字是 {grid.date} 事先算好的。這是模型在不同假設下的答案，不是預測價格會變成這樣。</p>
            </div>
          </section>
          <section class="panel">
            <h2>股價和波動度的所有組合<DemoTag /></h2>
            <p>信用利差{change(spread, ' 點')}時的理論價。點一格就改用那個組合。</p>
            <div class="scroll" tabindex={0} role="region" aria-label="股價與波動度的所有組合">
              <table class="combos">
                <thead><tr><th scope="col">股價</th>{volatilityChanges.map((value) => <th scope="col" class="num">波動度{change(value, ' 點')}</th>)}</tr></thead>
                <tbody>
                  {stockChanges.map((stockChange) => (
                    <tr>
                      <th scope="row">{change(stockChange, '%')}</th>
                      {volatilityChanges.map((volatilityChange) => (
                        <td class="num"><a href={linkWith({ stock: stockChange, volatility: volatilityChange })} aria-current={stockChange === stock && volatilityChange === volatility ? 'true' : undefined}>{formatNumber(find(stockChange, volatilityChange, spread))}</a></td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          </>
        )
      }
    </>
  );
}
