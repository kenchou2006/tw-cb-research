import { compareSeries, parseRange, RANGES, sliceRange, type Range } from '../lib/compare';
import { formatChange, formatMove, formatNumber, formatPercent } from '../lib/format';
import type { BondDetail } from '../api';
import type { DailyMetric } from '../lib/types';
import { BondHeader } from './BondHeader';
import { DemoTag } from './DemoTag';
import { LineChart } from './LineChart';
import { loadBond, loadBondPart, type Page, useSearch, useTitle } from './page';

interface Props extends Page<BondDetail> {
  history: DailyMetric[];
}

export const loadCompare = async () => {
  const [detail, history] = await Promise.all([loadBond(), loadBondPart<DailyMetric[]>('history')]);
  return { ...detail, history };
};

export function Compare({ meta, data: summary, history }: Props) {
  const { bond } = summary;
  const { hasBondQuotes } = meta;
  useTitle(`${bond.name}和${bond.stockName}比較`);
  const range = parseRange(useSearch().get('range')) ?? '1y';
  const { points, stats } = compareSeries(sliceRange(history, range));

  const rows = stats && [
    { label: '這段期間的漲跌', help: '用還原股價', pick: (side: typeof stats.bond) => formatPercent(side.totalReturn, { signed: true }) },
    { label: '跌最深的一次', help: '從高點到之後的低點', pick: (side: typeof stats.bond) => formatPercent(side.maxDrawdown) },
    { label: '起伏大小', help: '年化波動度', pick: (side: typeof stats.bond) => formatPercent(side.annualizedVolatility) },
    { label: '下跌時的起伏', help: '年化下檔標準差', pick: (side: typeof stats.bond) => formatPercent(side.downsideDeviation) },
  ];

  return (
    <>
      <BondHeader bond={bond} current="compare" />

      <section class="panel">
        <div class="switch-row">
          <span id="range">比較多久</span>
          <ul class="switch" aria-labelledby="range">
            {
              (Object.keys(RANGES) as Range[]).map((key) => (
                <li><a href={`?range=${key}`} aria-current={key === range ? 'true' : undefined}>{RANGES[key]}</a></li>
              ))
            }
          </ul>
        </div>
        {
          !stats || !rows ? (
            <p class="part">{hasBondQuotes ? '這段期間成交太少，不能比較。可以改選久一點的期間。' : '還沒有可轉債的市價，不能和股票比較。'}</p>
          ) : (
            <div class="result part">
              <h2>這段期間，可轉債{formatChange(stats.bond.totalReturn)}，股票{formatChange(stats.stock.totalReturn)}</h2>
              <LineChart
                key={range}
                label={`${bond.name}與${bond.stockName}的同期走勢`}
                labels={points.map((point) => point.date)}
                emptyText="無成交"
                series={[
                  { name: '可轉債', color: 'main', values: points.map((point) => point.bond) },
                  { name: '股票', color: 'ref', values: points.map((point) => point.stock) },
                ]}
              />
              <p class="small muted">{points[0]!.date} 當作 100。股票用還原股價，已經把配股配息算進去。</p>
              <details>
                <summary>每天的數字</summary>
                <div class="scroll" tabindex={0} role="region" aria-label="每天的數字">
                  <table>
                    <thead><tr><th scope="col">日期</th><th scope="col" class="num">可轉債</th><th scope="col" class="num">股票</th></tr></thead>
                    <tbody>
                      {points.toReversed().map((point) => (
                        <tr><td class="dates">{point.date}</td><td class="num">{point.bond === null ? '無成交' : formatNumber(point.bond)}</td><td class="num">{formatNumber(point.stock)}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </details>
            </div>
          )
        }
      </section>

      {
        stats && rows && (
          <section class="panel">
            <div class="two">
              <div>
                <h2>{stats.participation ? `股票漲 1%，可轉債平均${formatMove(stats.participation.up)}` : '成交日太少，算不出跟漲跟跌'}</h2>
                {stats.participation && (
                  <ul class="bars">
                    <li><span>股票漲 1%</span><i style={{ width: `${Math.max(0, Math.min(1, stats.participation.up)) * 100}%` }} aria-hidden="true" /><b>{formatMove(stats.participation.up)}</b></li>
                    <li><span>股票跌 1%</span><i style={{ width: `${Math.max(0, Math.min(1, stats.participation.down)) * 100}%` }} aria-hidden="true" /><b>{formatMove(-stats.participation.down)}</b></li>
                    {stats.modelParticipation !== null && <li class="ref"><span>模型算的</span><i style={{ width: `${Math.max(0, Math.min(1, stats.modelParticipation)) * 100}%` }} aria-hidden="true" /><b>{formatNumber(stats.modelParticipation)}%</b></li>}
                  </ul>
                )}
                <p class="small muted">橫條畫滿代表和股票一樣。前兩條用過去的漲跌估計。{stats.modelParticipation !== null && <>灰色是模型算出的跟隨程度，不分漲跌<DemoTag />。</>}</p>
              </div>
              <div>
                <h2>報酬和起伏</h2>
                <table>
                  <thead><tr><th scope="col">比什麼</th><th scope="col" class="num">可轉債</th><th scope="col" class="num">股票</th></tr></thead>
                  <tbody>
                    {rows.map(({ label, help, pick }) => (
                      <tr><th scope="row">{label}<div class="small muted">{help}</div></th><td class="num">{pick(stats.bond)}</td><td class="num">{pick(stats.stock)}</td></tr>
                    ))}
                  </tbody>
                </table>
                <p class="small muted after">只用可轉債有成交的 {stats.tradedDays} 天計算（全部 {stats.totalDays} 個交易日），股票取同一天。</p>
              </div>
            </div>
          </section>
        )
      }
    </>
  );
}
