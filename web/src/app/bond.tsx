import { activeNotice } from '../lib/checks';
import { choicesOf } from '../lib/choices';
import { yearsBetween } from '../lib/dates';
import { bondDeadlines, bondStatus } from '../lib/deadlines';
import { formatChange, formatHundredMillion, formatNumber, formatPercent, formatPoints, REASON_LABELS } from '../lib/format';
import { holdingReturn, issueParity, reducedRatio } from '../lib/metrics';
import { dayText, formatPerBond, parseCost, paybackOf } from '../lib/payback';
import { routeOf } from '../lib/route';
import type { CallTerm } from '../lib/types';
import type { BondDetail } from '../api';
import { to } from '../lib/paths';
import { BondHeader, researchPages } from './BondHeader';
import { DemoTag } from './DemoTag';
import { cx, go, type Page, useSearch, useTitle } from './page';
import { Timeline } from './Timeline';

/** 一張的面額 */
const FACE = 100_000;

export function Bond({ meta, data: summary }: Page<BondDetail>) {
  const { bond, latest, lastTrade, priceChange, conversionPrices, callTerms, callTrigger, explanation, financials, events, putPressure: pressure } = summary;
  const today = meta.dataDate;
  const day = (date: string) => dayText(date, today);

  const notice = activeNotice(events, today);
  const status = bondStatus(summary, events, today);
  const payback = paybackOf(summary, notice);
  const choices = choicesOf(summary, events, today);
  /** 橫條的長度：最多的那一項畫滿，面額畫一條直線 */
  const most = Math.max(FACE, ...choices.map(({ amount }) => amount ?? 0));

  // 最上面的一句話：哪天、拿回多少
  const amountText = payback.price === null ? '金額還沒有資料' : `一張拿回 ${formatPerBond(payback.price)}`;
  const headline = bond.delistedDate
    ? `已經在 ${bond.delistedDate} 下櫃，不能再交易`
    : payback.date === null
      ? '公司已公告贖回，日期還沒有資料'
      : `${day(payback.date)}${{ put: '可以賣回給公司', call: '會被公司贖回', maturity: '到期' }[payback.kind]}，${amountText}`;
  // 快到的期限。標題已經寫過的日期不再重複
  const next = bondDeadlines(summary, events, today)[0];
  const alert = !status?.alert
    ? null
    : next?.kind === 'put'
      ? `還有 ${next.days} 天`
      : next?.kind === 'maturity'
        ? `還有 ${next.days} 天${next.what.includes('最後轉換日') ? '，也是最後能換成股票的日子' : ''}`
        : status.alert;

  // 用自己的買價算，不需要市價
  const rawCost = useSearch().get('cost');
  const cost = parseCost(rawCost);
  const canCalculate = bond.delistedDate === null && bond.couponRate === 0 && payback.date !== null && payback.price !== null;
  const gain =
    canCalculate && typeof cost === 'number' ? holdingReturn(cost, { date: payback.date!, price: payback.price! }, today, bond.couponRate) : null;
  const difference = typeof cost === 'number' && payback.price !== null ? Math.round((payback.price - cost) * 1000) : 0;

  const share = pressure?.shareOfCurrentAssets ?? null;
  const lastReport = financials.at(-1);
  const reduced = reducedRatio(bond);
  const main = explanation?.contributions[0];

  const currentPrice = latest.conversionPrice;
  const nextPrice = conversionPrices.find(({ effectiveDate }) => effectiveDate > today);
  const parity = issueParity(summary);
  const termState = ({ kind, startDate, endDate }: CallTerm) => {
    if (bond.delistedDate) return '已下櫃';
    if (today < startDate) return '還沒開始適用';
    if (today > endDate) return '已經過了';
    if (kind === 'small_balance') return bond.outstandingAmount === null ? '不知道還沒還的金額' : `還剩 ${formatPercent(bond.outstandingAmount / bond.issueAmount, { digits: 0 })}`;
    if (!callTrigger || callTrigger.streak === null) return '不知道目前的轉換價，無法判斷';
    return callTrigger.streak === 0 ? '股價沒有達到' : `已經連續 ${callTrigger.streak} 天達到`;
  };
  const margin = (value: number | null, name: string) => (value === null ? '沒有資料' : `每 100 元營收，${name}${value < 0 ? '賠' : '賺'} ${formatNumber(Math.abs(value) * 100, 1)} 元`);
  const calculate = (event: Event) => {
    event.preventDefault();
    go(`?${new URLSearchParams({ cost: String(new FormData(event.target as HTMLFormElement).get('cost')) })}`);
  };
  useTitle(bond.name);

  return (
    <>
      <BondHeader bond={bond} current="bond" />

      <section class="panel">
        <h2>日期</h2>
        <p class="headline"><strong>{headline}</strong></p>
        {alert && <p class="near">{alert}</p>}
        <Timeline stops={routeOf(summary, events, today)} today={today} />
        {status && <p class="prose-width">{status.alert ? '不處理的話：' : ''}{status.idle.replace(/^什麼都不做，/, '')}</p>}
        {notice?.lastTradingDate && <p class="small muted">買進後第二個營業日才完成交割。在最後交易日買進，可能已經來不及轉換。</p>}
        {!bond.delistedDate && <p class="small muted">實際日期以公開資訊觀測站的公司公告和你的券商為準。持有 CBAS 的人要看自己的契約。</p>}
      </section>

      <section class="panel">
        <h2>{choices.length > 0 ? '可以怎麼做，一張拿到多少' : '下櫃前的價格'}</h2>
        {choices.length > 0 && (
          <>
            <table class="choices">
              <thead><tr><th scope="col">做法</th><th scope="col">時間</th><th scope="col" class="num">一張拿到</th><th scope="col">和面額比</th><th scope="col">說明</th></tr></thead>
              <tbody>
                {choices.map(({ key, action, when, amount, note, open }) => (
                  <tr class={cx([{ closed: !open }])}>
                    <th scope="row">{action}</th>
                    <td class="when">{when}</td>
                    <td class="num">{amount !== null ? `${formatNumber(amount, 0)} 元` : key === 'sell' ? (latest.volume === 0 ? '沒有成交' : '沒有市價') : key === 'convert' ? '算不出來' : '沒有資料'}</td>
                    <td class="draw">{amount !== null && <span class="bar" style={{ '--face': `${(FACE / most) * 100}%` }} aria-hidden="true"><i style={{ width: `${(amount / most) * 100}%` }} /></span>}</td>
                    <td class="note">{note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p class="small muted after">橫條上的直線是面額 {formatNumber(FACE, 0)} 元。金額沒有扣手續費和稅。</p>
          </>
        )}
        <div class={cx(['two', { part: choices.length > 0 }])}>
          <div>
            {choices.length > 0 && <h3>目前的價格</h3>}
            <dl class="pairs">
              <div><dt>市價</dt><dd>{latest.close !== null ? `${formatNumber(latest.close)}，一張 ${formatPerBond(latest.close)}` : latest.volume === null ? '沒有資料' : `當天沒有成交${lastTrade ? `，最近是 ${day(lastTrade.date)}的 ${formatNumber(lastTrade.close)}` : ''}`}</dd></div>
              {priceChange !== null && <div><dt>比前一次成交</dt><dd>{formatChange(priceChange)}</dd></div>}
              {latest.volume !== null && latest.volume > 0 && <div><dt>當天成交量</dt><dd>{formatNumber(latest.volume, 0)} 張</dd></div>}
              <div><dt>{bond.stockName}股價</dt><dd>{latest.stockClose === null ? '沒有資料' : `${formatNumber(latest.stockClose)} 元`}</dd></div>
              {latest.conversionValue !== null && <div><dt>換成股票的價值</dt><dd>{formatNumber(latest.conversionValue)}</dd></div>}
              {latest.premium !== null && <div><dt>溢價率</dt><dd>{formatPercent(latest.premium, { signed: true })}，買債券比直接換股{latest.premium >= 0 ? '貴' : '便宜'} {formatPercent(Math.abs(latest.premium))}</dd></div>}
              {latest.conversionPrice === null && parity !== null && <div><dt>股價 ÷ 發行時轉換價</dt><dd>{formatPercent(parity, { digits: 0 })}，轉換價可能調整過，只能粗略參考</dd></div>}
            </dl>
            <p class="small muted after">{latest.date} 的收盤資料。市價和換股價值以每 100 元面額計。</p>
          </div>
          {canCalculate && (
            <div id="cost">
              <h3>用你的買價算</h3>
              <form class="field" method="get" action="#cost" onSubmit={calculate}>
                <label for="price">買進的價格</label>
                <div>
                  <input id="price" name="cost" type="text" inputmode="decimal" autocomplete="off" value={rawCost ?? ''} aria-describedby="price-help" aria-invalid={cost === 'invalid' ? 'true' : undefined} required />
                  <button type="submit">計算</button>
                </div>
                <p class="small muted" id="price-help">可以打報價，例如 98.5，也可以打一張的總價，例如 98500。</p>
              </form>
              <div aria-live="polite">
                {cost === 'invalid' && <p class="result"><strong>看不懂「{rawCost}」。</strong>請打報價（例如 98.5）或一張的總價（例如 98500）。</p>}
                {gain && typeof cost === 'number' && (
                  <p class="result">
                    買一張花 {formatPerBond(cost)}，{day(payback.date!)}拿回 {formatPerBond(payback.price)}，
                    <strong>{difference === 0 ? '不賺不賠' : `${difference > 0 ? '多' : '少'} ${formatNumber(Math.abs(difference), 0)} 元`}（{formatPercent(gain.total, { signed: true })}{gain.annualized !== null && `，平均一年 ${formatPercent(gain.annualized, { signed: true })}`}）</strong>。
                    {payback.kind === 'call' && '這是什麼都不做的結果。'}沒有扣手續費和稅，也假設公司準時付錢。
                  </p>
                )}
              </div>
            </div>
          )}
        </div>
      </section>

      {
        pressure && (
          <section class="panel">
            <h2>公司付得出來嗎</h2>
            <p>
              <strong>{bond.isSecured ? `有擔保${bond.guarantor ? `，保證人是${bond.guarantor}` : ''}。` : '沒有擔保。'}</strong>
              {bond.isSecured ? '公司付不出來時，由保證人付。' : '公司付不出來時，沒有別人會代付。'}
            </p>
            <div class="two">
              <div>
                <h3>一年內賣回要付的錢</h3>
                {pressure.bonds.length === 0 ? (
                  <p>未來 12 個月，這家公司沒有可以賣回的可轉債。</p>
                ) : pressure.total === null ? (
                  <p>未來 12 個月有可以賣回的可轉債，但金額資料不完整，算不出總共要付多少。</p>
                ) : (
                  <>
                    <p>
                      大家全部賣回時，公司最多要付 {formatHundredMillion(pressure.total)}
                      {share !== null ? `，是流動資產的 ${formatPercent(share, { digits: 0 })}` : pressure.report ? '。財報沒有列出流動資產，不能比較' : '。還沒有財報可以比較'}
                      {pressure.shareOfWorkingCapital !== null ? `、營運資金的 ${formatPercent(pressure.shareOfWorkingCapital, { digits: 0 })}` : pressure.workingCapital !== null && pressure.workingCapital <= 0 && '。營運資金不是正的，流動資產不夠還一年內的債'}。
                    </p>
                    {share !== null && pressure.currentAssets !== null && (
                      <ul class="bars">
                        {[
                          { name: '最多要付', value: pressure.total, ref: false },
                          { name: '流動資產', value: pressure.currentAssets, ref: true },
                          ...(pressure.workingCapital !== null && pressure.workingCapital > 0 ? [{ name: '營運資金', value: pressure.workingCapital, ref: true }] : []),
                        ].map(({ name, value, ref }) => (
                          <li class={cx([{ ref }])}><span>{name}</span><i style={{ width: `${(value / Math.max(pressure.total!, pressure.currentAssets!)) * 100}%` }} aria-hidden="true" /><b>{formatNumber(value / 1e8, 1)} 億</b></li>
                        ))}
                      </ul>
                    )}
                    <p class="small muted">股價比轉換價高時，很多人會換成股票，實際付的通常比較少。營運資金是流動資產減流動負債。{notice && pressure.bonds.some((item) => item.code === bond.code) && '這檔已經公告贖回，不會等到賣回日，但金額仍然算進去。'}</p>
                  </>
                )}
                {pressure.bonds.length > 0 && (
                  <details>
                    <summary>這家公司要付的是哪幾檔</summary>
                    <div class="scroll">
                      <table>
                        <thead><tr><th scope="col">債券</th><th scope="col">賣回日</th><th scope="col" class="num">還沒還的</th><th scope="col" class="num">賣回價</th><th scope="col" class="num">最多要付</th><th scope="col">擔保</th></tr></thead>
                        <tbody>
                          {pressure.bonds.map((item) => (
                            <tr><td class="nowrap"><a href={to(`/cb/${item.code}`)}>{item.name}</a></td><td class="dates">{item.putDate}</td><td class="num">{formatHundredMillion(item.outstandingAmount)}</td><td class="num">{formatNumber(item.putPrice)}</td><td class="num">{formatHundredMillion(item.amount)}</td><td class="nowrap">{item.isSecured ? '有' : '沒有'}</td></tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </details>
                )}
              </div>
              <div>
                <h3>財報{lastReport && `：${lastReport.year} 年第 ${lastReport.quarter} 季`}</h3>
                {lastReport ? (
                  <>
                    <table>
                      <thead><tr><th scope="col">項目</th><th scope="col" class="num">數字</th><th scope="col">意思</th></tr></thead>
                      <tbody>
                        <tr><th scope="row">負債比</th><td class="num">{formatPercent(lastReport.debtRatio, { digits: 0 })}</td><td>每 100 元資產有 {formatNumber(lastReport.debtRatio * 100, 0)} 元是借來的</td></tr>
                        <tr><th scope="row">流動比</th><td class="num">{formatPercent(lastReport.currentRatio, { digits: 0 })}</td><td>{lastReport.currentRatio === null ? '這類公司不適用' : `一年內能變現的是要還的 ${formatNumber(lastReport.currentRatio, 1)} 倍`}</td></tr>
                        <tr><th scope="row">營業利益率</th><td class="num">{formatPercent(lastReport.operatingMargin)}</td><td>{margin(lastReport.operatingMargin, '本業')}</td></tr>
                        <tr><th scope="row">淨利率</th><td class="num">{formatPercent(lastReport.netMargin)}</td><td>{margin(lastReport.netMargin, '最後')}</td></tr>
                      </tbody>
                    </table>
                    <p class="small muted after">{lastReport.publishedDate} 取得。這些數字不能用來判斷公司會不會違約。</p>
                    <details>
                      <summary>看前幾季</summary>
                      <div class="scroll">
                        <table>
                          <thead><tr><th scope="col">季別</th><th scope="col" class="num">負債比</th><th scope="col" class="num">流動比</th><th scope="col" class="num">營業利益率</th><th scope="col" class="num">淨利率</th><th scope="col">最早可用日</th></tr></thead>
                          <tbody>
                            {financials.toReversed().map((report) => (
                              <tr><td class="nowrap">{report.year} 第 {report.quarter} 季</td><td class="num">{formatPercent(report.debtRatio)}</td><td class="num">{formatPercent(report.currentRatio)}</td><td class="num">{formatPercent(report.operatingMargin)}</td><td class="num">{formatPercent(report.netMargin)}</td><td class="dates">{report.publishedDate}</td></tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      <p class="small muted after">營業利益率和淨利率是當年度累計數，不同季不適合直接比。最早可用日是公布日，不知道時是本站第一次取得的日期。</p>
                    </details>
                  </>
                ) : (
                  <p>還沒有這家公司的財報。</p>
                )}
              </div>
            </div>
          </section>
        )
      }

      <section class="panel">
        <h2>條款</h2>
        <div class="two">
          <div>
            <h3>換成股票</h3>
            <dl class="pairs">
              {currentPrice !== null ? (
                <>
                  <div><dt>轉換價</dt><dd>{formatNumber(currentPrice)} 元，一張可以換 {formatNumber(100_000 / currentPrice, 0)} 股</dd></div>
                  {nextPrice && <div><dt>之後的轉換價</dt><dd>{day(nextPrice.effectiveDate)}起改成 {formatNumber(nextPrice.price)} 元</dd></div>}
                </>
              ) : (
                <div><dt>發行時轉換價</dt><dd>{formatNumber(bond.issueConversionPrice)} 元。之後可能調整過，目前查不到紀錄，請看公司公告</dd></div>
              )}
              <div><dt>可換期間</dt><dd>{bond.conversionStartDate ?? '不知道'} 到 {(notice ? notice.lastConversionDate : bond.conversionEndDate) ?? '不知道'}{notice?.lastConversionDate && '，因為公司贖回而提早結束'}</dd></div>
            </dl>
            {
              conversionPrices.length > 1 && (
                <details>
                  <summary>轉換價改過幾次</summary>
                  <table>
                    <thead><tr><th scope="col">開始日</th><th scope="col" class="num">轉換價</th><th scope="col">原因</th></tr></thead>
                    <tbody>
                      {conversionPrices.toReversed().map((change) => (
                        <tr><td class="dates">{change.effectiveDate}{change.effectiveDate > today && '（還沒開始）'}</td><td class="num">{formatNumber(change.price)}</td><td>{REASON_LABELS[change.reason]}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </details>
              )
            }
          </div>
          <div>
            <h3>發行資料</h3>
            <dl class="pairs">
              <div><dt>發行日</dt><dd class="dates">{bond.issueDate}</dd></div>
              <div><dt>到期日</dt><dd>{bond.maturityDate}{notice ? '（會提前贖回）' : !bond.delistedDate && `，剩 ${formatNumber(yearsBetween(today, bond.maturityDate), 1)} 年`}</dd></div>
              <div><dt>發行總額</dt><dd>{formatHundredMillion(bond.issueAmount)}</dd></div>
              <div><dt>還沒還的</dt><dd>{bond.outstandingAmount === null ? '沒有資料' : `${formatHundredMillion(bond.outstandingAmount)}${reduced !== null && reduced > 0 ? `，已經少了 ${formatPercent(reduced, { digits: 0 })}` : ''}`}</dd></div>
              <div><dt>利息</dt><dd>{bond.couponRate === 0 ? '沒有利息' : `每年 ${formatPercent(bond.couponRate)}`}</dd></div>
            </dl>
          </div>
        </div>
        <div class="part">
          <h3>公司可以提前贖回的條件</h3>
          {callTerms.length === 0 ? (
            <p>還沒有這檔債券的贖回條件，請看發行辦法。</p>
          ) : (
            <>
              <div class="scroll">
                <table class="stack">
                  <thead><tr><th scope="col">條件</th><th scope="col">適用期間</th><th scope="col">現在</th><th scope="col" class="num">一張付</th></tr></thead>
                  <tbody>
                    {callTerms.map((term) => (
                      <tr>
                        <td data-label="條件">{term.kind === 'price_trigger' ? `股價連續 ${term.triggerDays} 個交易日達到轉換價的 ${formatPercent(term.triggerRatio, { digits: 0 })}` : `沒還的金額低於發行總額的 ${formatPercent(term.triggerRatio, { digits: 0 })}`}</td>
                        <td data-label="適用期間">{`${term.startDate} 到 ${term.endDate}`}</td>
                        <td data-label="現在">{termState(term)}</td>
                        <td class="num" data-label="一張付">{formatPerBond(term.redemptionPrice)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p class="small muted after">公司有權這樣做，但不一定會做。{notice && `已經在 ${notice.announcedDate} 公告贖回。`}</p>
            </>
          )}
        </div>
      </section>

      <section class="panel">
        <h2>研究<DemoTag /></h2>
        <p class="muted">下面是模型算的，不是公平價格，和上面拿回多少錢無關。</p>
        <dl class="pairs prose-width">
          <div><dt>市價和理論價</dt><dd>{latest.theoreticalPrice === null ? '還沒有理論價' : latest.deviation === null ? `理論價 ${formatNumber(latest.theoreticalPrice)}，當天沒有市價可以比較` : `市價 ${formatNumber(latest.close)}，理論價 ${formatNumber(latest.theoreticalPrice)}，市價${latest.deviation < 0 ? '低' : '高'} ${formatPercent(Math.abs(latest.deviation))}`}</dd></div>
          {main && <div><dt>影響最大的因素</dt><dd>{main.feature}，{formatPoints(main.shapValue)}</dd></div>}
        </dl>
        <ul class="links">
          {researchPages(bond.code, meta.hasBondQuotes).map(({ href, label, about }) => <li><a href={href}>{label}</a><span>{about}</span></li>)}
        </ul>
      </section>
    </>
  );
}
