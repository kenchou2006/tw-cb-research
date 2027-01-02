import { activeNotice, UNITS_PER_BOND } from '../lib/checks';
import { choicesOf } from '../lib/choices';
import { yearsBetween } from '../lib/dates';
import { bondDeadlines, bondStatus } from '../lib/deadlines';
import { EMPTY, formatHundredMillion, formatNumber, formatPercent, REASON_LABELS } from '../lib/format';
import { holdingReturn } from '../lib/metrics';
import { dayText, formatPerBond, parseCost, paybackOf } from '../lib/payback';
import { routeOf } from '../lib/route';
import type { BondDetail } from '../api';
import { to } from '../lib/paths';
import { BondHeader } from './BondHeader';
import { Route } from './Route';
import { cx, go, type Page, useSearch, useTitle } from './page';

export function Bond({ meta, data: summary }: Page<BondDetail>) {
  const { bond, latest, conversionPrices, callTerms, callTrigger, financials, events, putPressure: pressure } = summary;
  const today = meta.dataDate;
  const day = (date: string) => dayText(date, today);

  const notice = activeNotice(events, today);
  const status = bondStatus(summary, events, today);
  const payback = paybackOf(summary, notice);
  const choices = choicesOf(summary, events, today);
  // 一張的面額，畫成直線當比較基準
  const FACE = 100 * UNITS_PER_BOND;
  const most = Math.max(...choices.map(({ amount }) => amount ?? 0), FACE);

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
      ? `還有 ${next.days} 天，要在這之前自己申請`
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

  const currentPrice = latest.conversionPrice;
  const nextPrice = conversionPrices.find(({ effectiveDate }) => effectiveDate > today);
  const calculate = (event: Event) => {
    event.preventDefault();
    go(`?${new URLSearchParams({ cost: String(new FormData(event.target as HTMLFormElement).get('cost')) })}`);
  };
  useTitle(bond.name);

  return (
    <>
      <BondHeader bond={bond} current="bond" />

      <section>
        <h2 class="headline">{headline}</h2>
        {alert && <p class="alert"><strong class="due">{alert}</strong></p>}
        <Route stops={routeOf(summary, events, today)} today={today} />
      </section>

      {
        choices.length > 0 && (
          <section class="section">
            <h2>手上有一張，可以怎麼做</h2>
            <ul class="choices">
              {choices.map(({ key, action, when, amount, note, open }) => (
                <li class={cx([{ closed: !open }])}>
                  <h3>{action}</h3>
                  <p class="when">{when}</p>
                  <p class="amount">
                    {amount === null ? <b class="unknown">{key === 'sell' ? (latest.volume === 0 ? '當天沒有成交' : '還沒有市價') : key === 'convert' ? '還算不出來' : '金額還沒有資料'}</b> : <><span class="bar" style={{ '--face': `${(FACE / most) * 100}%` }} aria-hidden="true"><i style={{ width: `${(amount / most) * 100}%` }} /></span><b>{formatNumber(amount, 0)} 元</b></>}
                  </p>
                  <p class="small muted">{note}</p>
                </li>
              ))}
            </ul>
            <p class="small muted">金額是一張拿到的錢，直線是面額 100,000 元。沒有扣手續費和稅。實際日期以公開資訊觀測站的公司公告和你的券商為準。持有 CBAS 的人要看自己的契約。</p>
          </section>
        )
      }

      {
        canCalculate && (
          <section class="section" id="cost">
            <h2>用你的買價算，賺還是賠</h2>
            <form class="field" method="get" action="#cost" onSubmit={calculate}>
              <label for="price">你買進的價格</label>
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
          </section>
        )
      }

      {
        pressure && (
          <section class="section">
            <h2>公司付得出來嗎</h2>
            <div class="two">
              <div>
                <p>
                  <strong>{bond.isSecured ? `有擔保${bond.guarantor ? `，保證人是${bond.guarantor}` : ''}。` : '沒有擔保。'}</strong>
                  {bond.isSecured ? '公司付不出來時，由保證人付。' : '公司付不出來時，沒有別人會代付。'}
                </p>
            {notice && pressure.bonds.some((item) => item.code === bond.code) && <p>這檔已經公告贖回，不會等到賣回日。下面的金額仍然把它算進去。</p>}
                {pressure.bonds.length === 0 ? (
                  <p>未來 12 個月，這家公司沒有可以賣回的可轉債。</p>
                ) : pressure.total === null ? (
                  <p>未來 12 個月有可以賣回的可轉債，但金額資料不完整，算不出總共要付多少。</p>
                ) : share === null ? (
                  <p>未來 12 個月，如果大家全部賣回，公司最多要付 {formatHundredMillion(pressure.total)}。{pressure.report ? '這家公司的財報沒有列出流動資產，所以不能比較。' : '還沒有財報可以比較。'}</p>
                ) : (
                  <>
                    <p>未來 12 個月，如果大家全部賣回，公司最多要付 {formatHundredMillion(pressure.total)}，是流動資產的 {formatPercent(share, { digits: 0 })}。股價比轉換價高時，很多人會換成股票，實際付的通常比較少。</p>
                    <ul class="bars">
                      <li><span>最多要付</span><i style={{ width: `${Math.min(share, 1) * 100}%` }} aria-hidden="true" /><b>{formatNumber(pressure.total / 1e8, 1)} 億</b></li>
                      <li class="assets"><span>流動資產</span><i style={{ width: `${Math.min(1 / share, 1) * 100}%` }} aria-hidden="true" /><b>{formatNumber((pressure.currentAssets ?? 0) / 1e8, 1)} 億</b></li>
                    </ul>
                  </>
                )}
                {pressure.bonds.length > 0 && (
                  <details>
                    <summary>這家公司要付的是哪幾檔</summary>
                    <div class="scroll">
                      <table>
                        <thead><tr><th scope="col">債券</th><th scope="col">賣回日</th><th scope="col" class="num">最多要付</th></tr></thead>
                        <tbody>
                          {pressure.bonds.map((item) => (
                            <tr><td><a href={to(`/cb/${item.code}`)}>{item.name}</a></td><td class="dates">{item.putDate}</td><td class="num">{formatHundredMillion(item.amount)}</td></tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </details>
                )}
              </div>
              <div>
                {lastReport ? (
                  <>
                    <dl class="pairs">
                      <div><dt>最新財報</dt><dd>{lastReport.year} 年第 {lastReport.quarter} 季，{lastReport.publishedDate} 取得</dd></div>
                      <div><dt>負債比</dt><dd>{formatPercent(lastReport.debtRatio, { digits: 0 })}，每 100 元資產有 {formatNumber(lastReport.debtRatio * 100, 0)} 元是借來的</dd></div>
                      <div><dt>流動比</dt><dd>{lastReport.currentRatio === null ? '這類公司不適用' : `${formatPercent(lastReport.currentRatio, { digits: 0 })}，一年內能變現的是要還的 ${formatNumber(lastReport.currentRatio, 1)} 倍`}</dd></div>
                      <div><dt>淨利率</dt><dd>{lastReport.netMargin === null ? '沒有資料' : `${formatPercent(lastReport.netMargin)}，每 100 元營收${lastReport.netMargin < 0 ? '賠' : '賺'} ${formatNumber(Math.abs(lastReport.netMargin) * 100, 1)} 元`}</dd></div>
                    </dl>
                    <details>
                      <summary>看前幾季</summary>
                      <div class="scroll">
                        <table>
                          <thead><tr><th scope="col">季別</th><th scope="col" class="num">負債比</th><th scope="col" class="num">流動比</th><th scope="col" class="num">營業利益率</th><th scope="col" class="num">淨利率</th></tr></thead>
                          <tbody>
                            {financials.toReversed().map((report) => (
                              <tr><td class="nowrap">{report.year} 第 {report.quarter} 季</td><td class="num">{formatPercent(report.debtRatio)}</td><td class="num">{formatPercent(report.currentRatio)}</td><td class="num">{formatPercent(report.operatingMargin)}</td><td class="num">{formatPercent(report.netMargin)}</td></tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      <p class="small muted">營業利益率和淨利率是當年度累計數，不同季不適合直接比。</p>
                    </details>
                  </>
                ) : (
                  <p class="muted">還沒有這家公司的財報。</p>
                )}
                <p class="small muted after">這些數字不能用來判斷公司會不會違約。</p>
              </div>
            </div>
          </section>
        )
      }

      <section class="section">
        <h2>這檔債券的規則</h2>
        <div class="rules">
          <div>
            <h3>換成股票</h3>
            <dl class="pairs">
              {
                currentPrice !== null ? (
                  <>
                    <div><dt>轉換價</dt><dd>{formatNumber(currentPrice)} 元，一張可以換 {formatNumber(100_000 / currentPrice, 0)} 股</dd></div>
                    {nextPrice && <div><dt>之後會改</dt><dd>{day(nextPrice.effectiveDate)}起改成 {formatNumber(nextPrice.price)} 元</dd></div>}
                  </>
                ) : (
                  <div><dt>發行時轉換價</dt><dd>{formatNumber(bond.issueConversionPrice)} 元。之後可能調整過，目前查不到紀錄，請看公司公告</dd></div>
                )
              }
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
            <h3>公司可以提前贖回的條件</h3>
            {
              callTerms.length === 0 ? (
                <p>還沒有這檔債券的贖回條件，請看發行辦法。</p>
              ) : (
                <>
                  <dl class="pairs">
                    {callTerms.map((term) => (
                      <div>
                        <dt>{term.kind === 'price_trigger' ? '股價漲很多' : '剩下很少'}</dt>
                        <dd>{term.kind === 'price_trigger' ? `股價連續 ${term.triggerDays} 個交易日達到轉換價的 ${formatPercent(term.triggerRatio, { digits: 0 })}` : `沒還的金額低於發行總額的 ${formatPercent(term.triggerRatio, { digits: 0 })}`}</dd>
                      </div>
                    ))}
                    {!bond.delistedDate && !notice && callTrigger && (
                      <div><dt>現在</dt><dd>{callTrigger.streak === null ? '不知道目前的轉換價，無法判斷' : callTrigger.streak === 0 ? '股價目前沒有達到' : `股價已經連續 ${callTrigger.streak} 天達到，還沒有贖回公告`}</dd></div>
                    )}
                  </dl>
                  <p class="small muted after">公司有權這樣做，但不一定會做。</p>
                </>
              )
            }
          </div>
          <div>
            <h3>發行資料</h3>
            <dl class="pairs">
              <div><dt>發行日</dt><dd class="dates">{bond.issueDate}</dd></div>
              <div><dt>到期日</dt><dd class="dates">{bond.maturityDate}{notice ? '（會提前贖回）' : !bond.delistedDate && `，剩 ${formatNumber(yearsBetween(today, bond.maturityDate), 1)} 年`}</dd></div>
              <div><dt>發行總額</dt><dd>{formatHundredMillion(bond.issueAmount)}</dd></div>
              <div><dt>還沒還的</dt><dd>{bond.outstandingAmount === null ? EMPTY : formatHundredMillion(bond.outstandingAmount)}</dd></div>
              <div><dt>利息</dt><dd>{bond.couponRate === 0 ? '沒有利息' : `每年 ${formatPercent(bond.couponRate)}`}</dd></div>
            </dl>
          </div>
        </div>
      </section>
    </>
  );
}
