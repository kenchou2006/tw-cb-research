import { credibility } from '../lib/checks';
import { formatBondPrice, formatNumber, formatPercent, MODEL_LABELS } from '../lib/format';
import { deviationChange, moneyness, MONEYNESS_LABELS, priceDeviation, untradedRatio } from '../lib/metrics';
import type { BondDetail } from '../api';
import type { BondSummary, DailyMetric, ScenarioGrid } from '../lib/types';
import { to } from '../lib/paths';
import { BondHeader } from './BondHeader';
import { ContributionChart } from './ContributionChart';
import { DemoTag } from './DemoTag';
import { LineChart } from './LineChart';
import { RangeMark } from './RangeMark';
import { getJson, loadBond, loadBondPart, type Page, useTitle } from './page';

interface Props extends Page<BondDetail> {
  history: DailyMetric[];
  grid: ScenarioGrid | null;
  /** 還在流通的債券，用來找性質相近的 */
  all: BondSummary[];
}

export const loadBondResearch = async () => {
  const [detail, history, grid, all] = await Promise.all([
    loadBond(),
    loadBondPart<DailyMetric[]>('history'),
    loadBondPart<ScenarioGrid | null>('scenarios'),
    getJson<BondSummary[]>('/bonds'),
  ]);
  return { ...detail, history, grid, all: all.data };
};

export function BondResearch({ meta, data: summary, history, grid, all }: Props) {
  const { bond, latest, lastTrade, explanation } = summary;
  useTitle(`${bond.name}的市價和理論價`);
  const hasTheory = history.some((day) => day.theoreticalPrice !== null);
  const reliable = credibility(history, grid);
  const traded = history.filter((day) => day.deviation !== null);
  const above = traded.filter((day) => day.deviation! > 0).length;
  const recent = traded.at(-1);
  const change = deviationChange(history, 60);
  const changes = [20, 60].map((days) => ({ days, change: deviationChange(history, days) }));
  const untraded = untradedRatio(history, 60);

  const headline = !hasTheory
    ? '還沒有理論價可以比較'
    : latest.deviation !== null
      ? `市價比理論價${latest.deviation < 0 ? '低' : '高'} ${formatPercent(Math.abs(latest.deviation))}`
      : recent
        ? `當天沒有成交。${recent.date} 的市價比理論價${recent.deviation! < 0 ? '低' : '高'} ${formatPercent(Math.abs(recent.deviation!))}`
        : '沒有成交過，不能比較';

  const stable = reliable && {
    below: `換 ${reliable.count} 組假設重算，市價都比理論價低`,
    above: `換 ${reliable.count} 組假設重算，市價都比理論價高`,
    mixed: '換一組假設，答案就可能相反',
    none: '當天沒有市價，只能看理論價的範圍',
  }[reliable.direction ?? 'none'];

  const unchanged = grid?.points.filter((point) => point.stockChange === 0) ?? [];
  const unique = (values: number[]) => [...new Set(values)].sort((a, b) => a - b);
  const volatilities = unique(unchanged.map((point) => point.volatilityChange));
  const spreads = unique(unchanged.map((point) => point.creditSpreadChange));
  const step = (value: number) => (value === 0 ? '不變' : `${value > 0 ? '+' : '−'}${formatNumber(Math.abs(value) * 100, 0)} 點`);

  const main = explanation?.contributions[0];
  const group = moneyness(latest.conversionValue);
  const average = (values: number[]) => (values.length === 0 ? null : values.reduce((sum, value) => sum + value, 0) / values.length);
  const peers = group === null ? [] : all.filter((item) => item.bond.code !== bond.code && item.bond.delistedDate === null && moneyness(item.latest.conversionValue) === group);
  const peerAverage = average(peers.flatMap(({ latest }) => latest.deviation ?? []));
  const quoted = history.filter((day) => day.volume !== null).length;

  return (
    <>
      <BondHeader bond={bond} current="research" />

      <section class="panel">
        <h2>{headline}<DemoTag /></h2>
        {
          hasTheory ? (
            <>
              <p class="prose-width">
                {latest.theoreticalPrice !== null && `模型算出的理論價是 ${formatNumber(latest.theoreticalPrice)}，市價${latest.close === null ? formatBondPrice(latest) : `是 ${formatNumber(latest.close)}`}。`}
                {traded.length > 0 && `有成交的 ${traded.length} 天裡，市價比較高的有 ${above} 天，比較低的有 ${traded.length - above} 天。`}
              </p>
              <LineChart
                label={`${bond.name}的市價與理論價`}
                labels={history.map((day) => day.date)}
                emptyText="無成交"
                series={[
                  { name: '市價', color: 'main', values: history.map((day) => day.close) },
                  { name: '理論價', color: 'ref', values: history.map((day) => day.theoreticalPrice) },
                ]}
              />
              <p class="small muted">每 100 元面額的價格。沒有成交的日子沒有市價，線會直接連到下一個成交日。點圖上任一天可以看數字。</p>
              <details>
                <summary>每天的數字</summary>
                <div class="scroll" tabindex={0} role="region" aria-label="每天的數字">
                  <table>
                    <thead><tr><th scope="col">日期</th><th scope="col" class="num">市價</th><th scope="col" class="num">理論價</th><th scope="col" class="num">差多少</th><th scope="col" class="num">換股價值</th><th scope="col" class="num">轉換價</th></tr></thead>
                    <tbody>
                      {history.toReversed().map((day) => (
                        <tr><td class="dates">{day.date}</td><td class="num">{formatBondPrice(day)}</td><td class="num">{formatNumber(day.theoreticalPrice)}</td><td class="num">{formatPercent(day.deviation, { signed: true })}</td><td class="num">{formatNumber(day.conversionValue)}</td><td class="num">{formatNumber(day.conversionPrice)}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </details>
            </>
          ) : (
            <p class="prose-width">理論價的模型還沒完成，或還沒有這檔債券的市價。<a href={to('/about#missing')}>還缺什麼資料</a></p>
          )
        }
      </section>

      {
        reliable && stable && (
          <section class="panel">
            <h2>{stable}<DemoTag /></h2>
            <p class="prose-width">理論價要先假設股價起伏多大（波動度）、公司借錢要多付多少利率（信用利差）。換假設後，理論價落在 {formatNumber(reliable.low)} 到 {formatNumber(reliable.high)} 之間。</p>
            <RangeMark low={reliable.low} high={reliable.high} base={latest.theoreticalPrice} market={reliable.close} />
            <p class="small muted">就算每組假設的答案都一樣，也不代表市價錯了，因為用的是同一個模型。</p>
            {reliable.close !== null && (
              <details>
                <summary>每一組假設的差距</summary>
                <div class="scroll">
                  <table>
                    <thead><tr><th scope="col">信用利差</th>{volatilities.map((value) => <th scope="col" class="num">波動度{step(value)}</th>)}</tr></thead>
                    <tbody>
                      {spreads.map((spread) => (
                        <tr>
                          <th scope="row">{step(spread)}</th>
                          {volatilities.map((volatility) => (
                            <td class="num">{formatPercent(priceDeviation(reliable.close, unchanged.find((point) => point.volatilityChange === volatility && point.creditSpreadChange === spread)?.theoreticalPrice ?? null), { digits: 2, signed: true })}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <p class="small muted">「點」是百分點。數字是市價比理論價高或低多少。</p>
              </details>
            )}
          </section>
        )
      }

      {
        explanation && main && (
          <section class="panel">
            <h2>影響最大的是「{main.feature}」<DemoTag /></h2>
            <p class="prose-width">
              另一個模型在找偏離的原因。{explanation.date} 它估計這檔偏離 {formatPercent(explanation.predictedDeviation, { digits: 2, signed: true })}，是從平均的 {formatPercent(explanation.baseValue, { digits: 2, signed: true })} 加上下面各項。
            </p>
            <ContributionChart explanation={explanation} />
            <p class="small muted">往右把市價推高，往左壓低。這只是模型裡的關聯，不是因果。</p>
          </section>
        )
      }

      {
        traded.length > 1 && (
          <section class="panel">
            <h2>{change ? `和 60 個交易日前比，差距${Math.abs(change.to) < Math.abs(change.from) ? '變小了' : '沒有變小'}` : '差距的變化'}<DemoTag /></h2>
            <ul class="prose-width">
              {changes.map(({ days, change }) => <li>{days} 個交易日：{change ? `從 ${change.fromDate} 的 ${formatPercent(change.from, { signed: true })}，變成 ${change.toDate} 的 ${formatPercent(change.to, { signed: true })}` : '資料不足'}</li>)}
            </ul>
            <LineChart
              label={`${bond.name}的市價比理論價高或低多少（%）`}
              labels={history.map((day) => day.date)}
              emptyText="無成交"
              baseline="理論價"
              series={[{ name: '市價', color: 'main', values: history.map((day) => (day.deviation === null ? null : day.deviation * 100)) }]}
            />
            <p class="small muted">單位是 %。灰線是理論價，藍線在下面代表市價比較低。只看一檔不能說明整個市場，整體結果在<a href={to('/research#q3')}>研究結果</a>。</p>
          </section>
        )
      }

      <section class="panel two">
        {
          group !== null && (
            <div>
              <h2>性質相近的債券</h2>
              <p>
                這檔屬於「{MONEYNESS_LABELS[group]}」：換成股票的價值{{ in: '在 110 以上', at: '在 90 到 110 之間', out: '在 90 以下' }[group]}。
                {peerAverage !== null && `其他${MONEYNESS_LABELS[group]}的債券，市價平均比理論價${peerAverage < 0 ? '低' : '高'} ${formatPercent(Math.abs(peerAverage))}${latest.deviation === null ? '' : `，這檔${latest.deviation < 0 ? '低' : '高'} ${formatPercent(Math.abs(latest.deviation))}`}。`}
              </p>
              {peers.length === 0 ? (
                <p class="muted">目前沒有其他同類的債券。</p>
              ) : (
                <div class="scroll">
                <table>
                  <thead><tr><th scope="col">債券</th><th scope="col" class="num">換股價值</th><th scope="col" class="num">溢價率</th><th scope="col" class="num">和理論價差<DemoTag /></th></tr></thead>
                  <tbody>
                    {peers.map((peer) => (
                      <tr><td class="nowrap"><a href={to(`/cb/${peer.bond.code}/research`)}>{peer.bond.name}</a></td><td class="num">{formatNumber(peer.latest.conversionValue)}</td><td class="num">{formatPercent(peer.latest.premium, { signed: true })}</td><td class="num">{formatPercent(peer.latest.deviation, { signed: true })}</td></tr>
                    ))}
                  </tbody>
                </table>
                </div>
              )}
            </div>
          )
        }
        <div>
          <h2>這些數字有多可靠</h2>
          <dl class="pairs">
            <div><dt>最近成交</dt><dd>{lastTrade?.date ?? '沒有資料'}</dd></div>
            <div><dt>沒有成交的日子</dt><dd>{untraded === null ? '還沒有市價資料' : `近 60 個交易日有 ${formatPercent(untraded, { digits: 0 })}，全部 ${quoted} 個交易日有 ${formatPercent(untradedRatio(history), { digits: 0 })}。比例越高，市價越可能是舊的`}</dd></div>
            <div><dt>轉換價</dt><dd>{latest.conversionPrice === null ? '沒有調整紀錄' : '已經套用調整紀錄'}</dd></div>
            {hasTheory && <div><dt>模型假設</dt><dd>波動度 {formatPercent(latest.volatility)}，信用利差 {formatPercent(latest.creditSpread)}，Delta {formatNumber(latest.delta)}</dd></div>}
            {meta.models.filter(({ kind }) => kind !== 'study').map((model) => <div><dt>{MODEL_LABELS[model.kind]}</dt><dd>{model.version}{model.trainEndDate && `，訓練資料到 ${model.trainEndDate}`}</dd></div>)}
          </dl>
        </div>
      </section>
    </>
  );
}
