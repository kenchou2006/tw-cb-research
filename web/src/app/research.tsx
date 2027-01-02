import { EMPTY, formatMove, formatNumber, formatPercent, GROUP_LABELS } from '../lib/format';
import type { PutWindowPoint } from '../lib/types';
import type { ResearchData } from '../api';
import { to } from '../lib/paths';
import { Coefficients } from './Coefficients';
import { DemoTag } from './DemoTag';
import { IntervalChart } from './IntervalChart';
import { LineChart } from './LineChart';
import { getJson, type Page } from './page';

export const loadResearch = () => getJson<ResearchData>('/research');

export function Research({ meta, data: study }: Page<ResearchData>) {
  const { marketDeviation: market, factorImportance: factors, putWindow } = study;
  const latest = market.at(-1);
  const isEmpty =
    !latest && factors.length === 0 && study.models.length === 0 && study.convergence.length === 0 && study.portfolios.length === 0 && study.regressions.length === 0;
  const FOLLOW = '股債參與程度';
  const horizons = [...new Set(study.convergence.map((row) => row.horizon))];
  const studyVersion = meta.models.find((model) => model.kind === 'study')?.version;

  const offsetLabel = (offset: number) =>
    offset === 0 ? '賣回日' : offset < 0 ? `賣回日前 ${-offset} 個交易日` : `賣回日後 ${offset} 個交易日`;
  // 沒有任何成交的日子也要占一格，橫軸間距才正確
  const offsets =
    putWindow.length > 0
      ? Array.from({ length: putWindow.at(-1)!.offset - putWindow[0]!.offset + 1 }, (_, i) => putWindow[0]!.offset + i)
      : [];
  const byOffset = new Map(putWindow.map((point) => [point.offset, point]));
  const putSeries = (pick: (point: PutWindowPoint) => number) =>
    offsets.map((offset) => {
      const point = byOffset.get(offset);
      return point ? pick(point) * 100 : null;
    });
  const offsetTicks = offsets.flatMap((offset, index) =>
    offset % 20 === 0 ? [{ index, label: offset === 0 ? '賣回日' : `${offset}` }] : [],
  );

  const longest = horizons.at(-1);
  const overall = study.convergence.find((row) => row.horizon === longest && row.group === 'all');
  // β 是偏離在這段期間改變的比例，負值代表縮小；畫圖時改成「縮小幾成」
  const shrink = (row: (typeof study.convergence)[number]) => ({
    name: GROUP_LABELS[row.group],
    value: -row.beta,
    low: row.high === null ? null : -row.high,
    high: row.low === null ? null : -row.low,
  });
  const convergenceTitle = !overall
    ? '還沒有結果'
    : overall.high !== null && overall.high < 0
      ? `${longest} 個交易日後，偏離平均縮小約 ${formatPercent(-overall.beta, { digits: 0 })}`
      : '還不能確定偏離會不會縮小';
  const participation = (variable: string) =>
    study.regressions.find((row) => row.study === '股債參與程度：日報酬' && row.variable === variable)?.coefficient ?? null;
  const up = participation('上漲');
  const down = participation('下跌');
  const topFactor = factors[0];
  const gain = (quintile: number) => study.portfolios.find((row) => row.horizon === longest && row.quintile === quintile)?.netReturn ?? null;
  const [lowest, highest] = [gain(1), gain(5)];

  // 先把四個答案放在一起，老師或評審不用捲到底
  const answers = [
    { id: 'q1', question: '市價有沒有偏離理論價？', answer: latest ? `最近一天，市價比理論價${latest.median < 0 ? '低' : '高'} ${formatPercent(Math.abs(latest.median))}（中位數）` : null },
    { id: 'q2', question: '什麼因素和偏離有關？', answer: topFactor ? `關聯最大的是「${topFactor.feature}」` : null },
    { id: 'q3', question: '偏離之後會不會消失？', answer: study.convergence.length > 0 ? convergenceTitle : null },
    { id: 'q4', question: '和直接買股票差在哪裡？', answer: up !== null && down !== null ? `股票漲 1%，可轉債平均${formatMove(up)}；股票跌 1%，平均${formatMove(-down)}` : null },
  ];
  const [first, second, third, fourth] = answers;

  return (
    <>
      {meta.isDemo ? (
        <p class="prose-width"><strong>研究還沒開始估計，四題都還沒有答案。</strong>下面的數字是虛構的，只用來示範做完後會怎麼呈現，不能引用。</p>
      ) : isEmpty ? (
        <p class="prose-width">研究還沒開始估計，所以還沒有答案。需要的資料和進度在<a href={to('/about#missing')}>方法與資料</a>。</p>
      ) : (
        studyVersion && <p class="prose-width">估計版本 {studyVersion}，資料到 {meta.dataDate}。</p>
      )}

      <section class="panel" aria-label="四個問題的答案">
        <table>
          <thead><tr><th scope="col">問題</th><th scope="col">目前的答案</th></tr></thead>
          <tbody>
            {answers.map(({ id, question, answer }, index) => (
              <tr><th scope="row">{index + 1}. {answer ? <a href={`#${id}`}>{question}</a> : question}</th><td>{answer ?? '還沒有答案'}</td></tr>
            ))}
          </tbody>
        </table>
      </section>

      {latest && <section class="panel" id="q1">
        <h2>1. {first!.question}</h2>
        <p class="prose-width">{first!.answer}。<DemoTag /></p>
        <LineChart
          label="每天市價比理論價高或低多少，取所有債券的中位數（%）"
          labels={market.map((day) => day.date)}
          emptyText="無成交"
          baseline="理論價"
          series={[{ name: '市價', color: 'main', values: market.map((day) => day.median * 100) }]}
        />
        <p class="small muted">單位是 %，取當天有成交的所有債券的中位數。藍線在灰線下面，代表市價比理論價低。{latest.date} 有 {latest.count} 檔成交。每一檔的差距在<a href={to('/bonds?view=theory')}>可轉債列表</a>。</p>
        <details>
          <summary>每天的數字</summary>
          <div class="scroll" tabindex={0} role="region" aria-label="每天的數字">
            <table>
              <thead><tr><th scope="col">日期</th><th scope="col" class="num">平均</th><th scope="col" class="num">中位數</th><th scope="col" class="num">檔數</th></tr></thead>
              <tbody>
                {market.toReversed().map((day) => (
                  <tr><td class="dates">{day.date}</td><td class="num">{formatPercent(day.average, { signed: true })}</td><td class="num">{formatPercent(day.median, { signed: true })}</td><td class="num">{day.count}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      </section>}

      {topFactor && <section class="panel" id="q2">
        <h2>2. {second!.question}</h2>
        <p class="prose-width">{second!.answer}。<DemoTag /></p>
        <ul class="bars prose-width">
          {factors.map((factor) => (
            <li>
              <span>{factor.feature}</span>
              <i style={{ width: `${(factor.meanAbsoluteShap / topFactor.meanAbsoluteShap) * 100}%` }} aria-hidden="true" />
              <b>{formatNumber(factor.meanAbsoluteShap * 100)}</b>
            </li>
          ))}
        </ul>
        <p class="small muted">每個因素平均讓模型的估計改變幾個百分點（|SHAP| 平均）。只是模型裡的關聯，不是因果。</p>
        {study.models.length > 0 && <details>
          <summary>模型準不準</summary>
          <table>
            <thead><tr><th scope="col">模型</th><th scope="col" class="num">樣本外 R²</th><th scope="col" class="num">平均絕對誤差</th></tr></thead>
            <tbody>{study.models.map((model) => <tr><td>{model.name}</td><td class="num">{formatNumber(model.outOfSampleR2)}</td><td class="num">{formatPercent(model.meanAbsoluteError)}</td></tr>)}</tbody>
          </table>
        </details>}
        <Coefficients rows={study.regressions.filter(({ study }) => !study.startsWith(FOLLOW))} title="迴歸的全部係數" help="變數已經標準化。係數是變數增加一個標準差時，偏誤改變多少（0.01 是 1 個百分點）。信賴區間含 0 時，不能說有關聯。" />
      </section>}

      {study.convergence.length > 0 && <section class="panel" id="q3">
        <h2>3. {third!.question}</h2>
        <p class="prose-width">{third!.answer}。<DemoTag /></p>
        <IntervalChart rows={study.convergence.filter((row) => row.horizon === longest).map(shrink)} />
        <details>
          <summary>{horizons.join(' 和 ')} 個交易日的全部數字</summary>
          <p>用當天的偏誤解釋之後的變動。β 小於 0，而且信賴區間不含 0，代表偏誤傾向縮小。</p>
          <div class="scroll">
            <table>
              <thead><tr><th scope="col">期間</th><th scope="col">樣本</th><th scope="col" class="num">β</th><th scope="col" class="num">95% 信賴區間</th><th scope="col" class="num">觀察值</th></tr></thead>
              <tbody>
                {study.convergence.map((row) => (
                  <tr><td class="nowrap">{row.horizon} 個交易日</td><td class="nowrap">{GROUP_LABELS[row.group]}</td><td class="num">{formatNumber(row.beta)}</td><td class="num">{row.low === null || row.high === null ? EMPTY : `${formatNumber(row.low)} 至 ${formatNumber(row.high)}`}</td><td class="num">{formatNumber(row.observations, 0)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>

        {putWindow.length > 1 && <div class="part">
          <h3>越接近賣回日，差距有沒有變小</h3>
          <p>持有人在賣回日可以用約定的價格賣回給公司，所以越接近那天，市價可能越貼近理論價。</p>
          <LineChart
            label="賣回日前後，市價和理論價平均差多少（%）"
            labels={offsets.map(offsetLabel)}
            ticks={offsetTicks}
            emptyText="無成交"
            series={[
              { name: '不分高低', color: 'main', values: putSeries((point) => point.averageAbsoluteDeviation) },
              { name: '分高低', color: 'ref', values: putSeries((point) => point.averageDeviation) },
            ]}
          />
          <p class="small muted">單位是 %，越接近 0 代表越接近理論價。藍線只看差多少，灰線分高低，正負會互相抵銷。橫軸是距離賣回日幾個交易日。檔數少的日子容易大幅跳動。</p>
          <details>
            <summary>每天的數字</summary>
            <div class="scroll" tabindex={0} role="region" aria-label="賣回日前後的數字">
              <table>
                <thead><tr><th scope="col">時間</th><th scope="col" class="num">平均（分高低）</th><th scope="col" class="num">平均（不分高低）</th><th scope="col" class="num">有成交檔數</th></tr></thead>
                <tbody>
                  {putWindow.map((point) => (
                    <tr><td class="nowrap">{offsetLabel(point.offset)}</td><td class="num">{formatPercent(point.averageDeviation, { signed: true })}</td><td class="num">{formatPercent(point.averageAbsoluteDeviation)}</td><td class="num">{point.count}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </div>}

        {study.portfolios.length > 0 && <div class="part">
          <h3>扣掉交易成本後，各組的報酬差多少<DemoTag /></h3>
          <p>
            每個月依偏誤由低到高分成五組。{longest} 個交易日後扣除成本，偏誤最低的一組是 {formatPercent(lowest, { signed: true })}，最高的一組是 {formatPercent(highest, { signed: true })}。過去的結果不代表未來。
          </p>
          <details>
            <summary>五組的全部數字</summary>
            <div class="scroll">
              <table>
                <thead><tr><th scope="col">組別</th>{horizons.map((horizon) => <><th scope="col" class="num">{horizon} 日報酬</th><th scope="col" class="num">{horizon} 日扣成本後</th></>)}</tr></thead>
                <tbody>
                  {[1, 2, 3, 4, 5].map((quintile) => (
                    <tr>
                      <td class="nowrap">第 {quintile} 組{quintile === 1 && '（偏誤最低）'}{quintile === 5 && '（偏誤最高）'}</td>
                      {horizons.map((horizon) => {
                        const row = study.portfolios.find((item) => item.horizon === horizon && item.quintile === quintile);
                        return <><td class="num">{formatPercent(row?.grossReturn ?? null, { signed: true })}</td><td class="num">{formatPercent(row?.netReturn ?? null, { signed: true })}</td></>;
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p class="small muted">成本包含手續費和估計的買賣價差。</p>
          </details>
        </div>}
      </section>}

      {up !== null && down !== null && <section class="panel" id="q4">
        <h2>4. {fourth!.question}</h2>
        <p class="prose-width">{fourth!.answer}。<DemoTag /></p>
        <ul class="bars prose-width">
          <li><span>股票漲 1%</span><i style={{ width: `${Math.max(0, Math.min(1, up)) * 100}%` }} aria-hidden="true" /><b>{formatMove(up)}</b></li>
          <li><span>股票跌 1%</span><i style={{ width: `${Math.max(0, Math.min(1, down)) * 100}%` }} aria-hidden="true" /><b>{formatMove(-down)}</b></li>
        </ul>
        <p class="small muted">橫條畫滿代表和股票一樣。用日報酬估計。</p>
        <Coefficients rows={study.regressions.filter(({ study }) => study.startsWith(FOLLOW))} title="估計值和誤差範圍" help="係數是股票變動 1% 時，可轉債平均變動多少 %。" />
      </section>}
    </>
  );
}
