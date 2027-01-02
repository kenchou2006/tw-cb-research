import { useEffect } from 'hono/jsx/dom';
import type { Market } from '../api';
import { activeNotice, UNITS_PER_BOND } from '../lib/checks';
import { daysBetween, yearsBetween } from '../lib/dates';
import { bondDeadlines, DEADLINE_DAYS, isNear, shortDate } from '../lib/deadlines';
import { EMPTY, formatBondPrice, formatNumber, formatPercent } from '../lib/format';
import { applyListQuery, parseListQuery, parseView, QUOTE_TABS, TABS, VIEWS, type Tab, type View } from '../lib/list-query';
import { holdingReturn, issueParity, reducedRatio } from '../lib/metrics';
import { PAYBACK_LABELS, paybackOf, spanText } from '../lib/payback';
import type { BondSummary } from '../lib/types';
import { to } from '../lib/paths';
import { DemoTag } from './DemoTag';
import { cx, go, type Page, useSearch, useTitle } from './page';

export function Bonds({ meta, data: { bonds: all, events } }: Page<Market>) {
  const params = useSearch();
  const today = meta.dataDate;
  const { query, errors } = parseListQuery(params);

  // 打的就是債券代號時，直接到那一檔
  const exact = query.q && all.find(({ bond }) => bond.code.toLowerCase() === query.q.toLowerCase());
  const exactCode = exact ? exact.bond.code : null;
  useEffect(() => {
    if (exactCode) location.replace(to(`/cb/${exactCode}`));
  }, [exactCode]);

  const hasTheory = all.some(({ latest }) => latest.theoreticalPrice !== null);
  const views = (Object.keys(VIEWS) as View[]).filter((view) => view !== 'theory' || hasTheory);
  const requested = parseView(params.get('view'));
  const view = views.includes(requested) ? requested : 'payback';
  const tabs = (VIEWS[view].tabs as readonly Tab[]).filter((tab) => meta.hasBondQuotes || !QUOTE_TABS.includes(tab));
  const tab = tabs.includes(query.tab) ? query.tab : 'all';
  const active = { ...query, tab };

  const eventsByCode = Map.groupBy(events, ({ code }) => code);
  const info = new Map(
    all.map((summary) => {
      const own = eventsByCode.get(summary.bond.code) ?? [];
      const notice = activeNotice(own, today);
      const back = paybackOf(summary, notice);
      return [
        summary.bond.code,
        {
          back,
          days: back.date === null ? null : daysBetween(today, back.date),
          next: bondDeadlines(summary, own, today)[0] ?? null,
          pause: own.find(({ type, endDate, startDate }) => type === 'conversion_suspension' && (endDate ?? startDate) >= today) ?? null,
        },
      ];
    }),
  );
  const of = ({ bond }: BondSummary) => info.get(bond.code)!;

  const count = (name: Tab) => applyListQuery(all, { ...active, tab: name }, today).length;
  const rows = applyListQuery(all, active, today);

  interface Column {
    key: string;
    label: string;
    /** 標題下的單位或說明 */
    unit?: string;
    numeric?: boolean;
    phone?: boolean;
    /** 在數字旁邊畫橫條 */
    draw?: 'gap';
    /** 模型算的，標題旁邊要註明 */
    model?: boolean;
    value: (item: BondSummary) => number | string | null;
    text: (item: BondSummary) => string;
    detail?: (item: BondSummary) => string | null;
  }

  const monthDay = (date: string) => `${Number(date.slice(5, 7))}/${Number(date.slice(8))}`;
  const amount = (price: number | null) => (price === null ? EMPTY : formatNumber(price * UNITS_PER_BOND, 0));
  /** 照市價買進，放到拿回錢那天；贖回中的不算，因為多半會先轉換 */
  const returnOf = (item: BondSummary) => {
    const { back } = of(item);
    if (back.kind === 'call' || back.date === null || back.price === null) return null;
    return holdingReturn(item.latest.close, { date: back.date, price: back.price }, today, item.bond.couponRate);
  };
  const marketReturn = (item: BondSummary) => returnOf(item)?.total ?? null;
  const convertState = (item: BondSummary) => {
    const { bond } = item;
    const { pause } = of(item);
    if (bond.delistedDate) return '已下櫃';
    if (bond.conversionStartDate && bond.conversionStartDate > today) return `${bond.conversionStartDate} 才開始`;
    if (pause && pause.startDate <= today) return pause.endDate ? `暫停到 ${monthDay(pause.endDate)}` : '暫停中';
    return pause && daysBetween(today, pause.startDate) <= DEADLINE_DAYS ? `可以，${monthDay(pause.startDate)} 起暫停` : '可以';
  };
  const market: Column = {
    key: 'price',
    label: '市價買一張',
    unit: '元',
    numeric: true,
    value: ({ latest }) => latest.close,
    text: ({ latest }) => (latest.close === null ? formatBondPrice(latest) : amount(latest.close)),
    detail: ({ latest, lastTrade }) => (latest.close === null && lastTrade ? `${monthDay(lastTrade.date)} 成交 ${amount(lastTrade.close)}` : null),
  };
  const COLUMNS: Record<Exclude<View, 'all'>, Column[]> = {
    payback: [
      {
        key: 'date',
        label: '哪天拿回',
        phone: true,
        value: (item) => of(item).back.date,
        text: (item) => of(item).back.date ?? '日期未知',
        detail: (item) => {
          const { back, days } = of(item);
          return `${PAYBACK_LABELS[back.kind]}${days === null || days < 0 ? '' : `，${days === 0 ? '今天' : `還有 ${spanText(days)}`}`}`;
        },
      },
      { key: 'amount', label: '一張拿回', unit: '元', numeric: true, phone: true, value: (item) => of(item).back.price, text: (item) => amount(of(item).back.price) },
      ...(meta.hasBondQuotes
        ? [market, { key: 'return', label: '照市價買進放到那天', numeric: true, value: marketReturn, text: (item) => formatPercent(marketReturn(item), { signed: true }), detail: (item) => { const yearly = returnOf(item)?.annualized ?? null; return yearly === null ? null : `一年 ${formatPercent(yearly, { signed: true })}`; } } satisfies Column]
        : []),
      { key: 'secured', label: '擔保', value: ({ bond }) => (bond.isSecured ? 0 : 1), text: ({ bond }) => (bond.isSecured ? '有' : '沒有'), detail: ({ bond }) => bond.guarantor },
    ],
    convert: [
      { key: 'stock', label: '股價', unit: '元', numeric: true, value: ({ latest }) => latest.stockClose, text: ({ latest }) => formatNumber(latest.stockClose) },
      ...(meta.hasBondQuotes
        ? ([
            { key: 'conversion', label: '轉換價', unit: '元', numeric: true, value: ({ latest }) => latest.conversionPrice, text: ({ latest }) => formatNumber(latest.conversionPrice) },
            { key: 'value', label: '一張換成股票', unit: '值多少元', numeric: true, phone: true, value: ({ latest }) => latest.conversionValue, text: ({ latest }) => amount(latest.conversionValue) },
            market,
            { key: 'premium', label: '溢價率', unit: '市價比換股貴多少', numeric: true, phone: true, value: ({ latest }) => latest.premium, text: ({ latest }) => formatPercent(latest.premium, { signed: true }) },
          ] satisfies Column[])
        : ([
            { key: 'conversion', label: '發行時轉換價', unit: '元', numeric: true, phone: true, value: ({ bond }) => bond.issueConversionPrice, text: ({ bond }) => formatNumber(bond.issueConversionPrice) },
            { key: 'parity', label: '股價 ÷ 發行時轉換價', numeric: true, phone: true, value: issueParity, text: (item) => formatPercent(issueParity(item), { digits: 0 }) },
          ] satisfies Column[])),
      { key: 'state', label: '現在能不能換', value: convertState, text: convertState },
    ],
    theory: [
      { key: 'price', label: '市價', unit: '每 100 元', numeric: true, value: ({ latest }) => latest.close, text: ({ latest }) => formatBondPrice(latest) },
      { key: 'theory', label: '理論價', unit: '每 100 元', numeric: true, model: true, value: ({ latest }) => latest.theoreticalPrice, text: ({ latest }) => formatNumber(latest.theoreticalPrice) },
      { key: 'deviation', label: '市價差多少', numeric: true, phone: true, draw: 'gap', value: ({ latest }) => latest.deviation, text: ({ latest }) => formatPercent(latest.deviation, { signed: true }) },
    ],
  };
  // 全部欄位：三種檢視的欄位接在一起，再加上只有這裡才看得到的
  const extras: Column[] = [
    {
      key: 'next',
      label: '下一個期限',
      value: (item) => of(item).next?.date ?? null,
      text: (item) => (of(item).next ? shortDate(of(item).next!.date) : EMPTY),
      detail: (item) => of(item).next?.what ?? null,
    },
    { key: 'years', label: '離到期', unit: '年', numeric: true, value: ({ bond }) => bond.maturityDate, text: ({ bond }) => formatNumber(Math.max(0, yearsBetween(today, bond.maturityDate)), 1) },
    { key: 'reduced', label: '已經減少', unit: '占發行總額', numeric: true, value: ({ bond }) => reducedRatio(bond), text: ({ bond }) => formatPercent(reducedRatio(bond), { digits: 0 }) },
    ...(meta.hasBondQuotes ? [{ key: 'volume', label: '成交量', unit: '張', numeric: true, value: ({ latest }) => latest.volume, text: ({ latest }) => formatNumber(latest.volume, 0) } satisfies Column] : []),
  ];
  const columns =
    view === 'all'
      ? [...COLUMNS.payback, ...COLUMNS.convert, ...(hasTheory ? COLUMNS.theory : []), ...extras].filter((column, index, list) => list.findIndex(({ key }) => key === column.key) === index)
      : COLUMNS[view];
  const nameOf = ({ bond }: BondSummary) => bond.code;

  // 沒有指定排序時，快拿回錢的排前面；換股和理論價的檢視照代號排
  const sortKey = [...columns.map(({ key }) => key), 'code'].find((key) => key === params.get('sort')) ?? (view === 'payback' || view === 'all' ? 'date' : 'code');
  const descending = params.get('dir') === 'desc';
  const sortValue = columns.find(({ key }) => key === sortKey)?.value ?? nameOf;
  rows.sort((a, b) => {
    const [left, right] = [sortValue(a), sortValue(b)];
    if (left === right) return a.bond.code.localeCompare(b.bond.code);
    if (left === null) return 1;
    if (right === null) return -1;
    return (left < right ? -1 : 1) * (descending ? -1 : 1);
  });
  const arrow = (key: string) => (key !== sortKey ? null : descending ? 'descending' : 'ascending');
  const nameOrder = arrow('code');

  const linkWith = (changes: Record<string, string>) => {
    const next = new URLSearchParams([...params].filter(([, value]) => value !== ''));
    for (const [name, value] of Object.entries(changes)) {
      if (value === '') next.delete(name);
      else next.set(name, value);
    }
    return next.size > 0 ? `?${next}` : to('/bonds');
  };

  // 查股票時，標題直接說這家公司有幾檔
  const first = rows[0]?.bond;
  const oneStock = query.q !== '' && first !== undefined && rows.every(({ bond }) => bond.stockId === first.stockId);
  const TITLES: Record<Tab, string> = {
    all: '全部可轉債',
    new: '剛發行的可轉債',
    put: '一年內可以賣回的可轉債',
    maturing: '一年內到期的可轉債',
    'low-premium': '溢價率 5% 以下的可轉債',
    'below-model': '市價低於理論價的可轉債',
    delisted: '已經下櫃的可轉債',
  };
  const title =
    query.q === ''
      ? view === 'theory' && tab === 'all'
        ? '每一檔，市價和理論價差多少'
        : TITLES[tab]
      : first === undefined
        ? `找不到「${query.q}」`
        : oneStock
          ? `${first.stockName}（${first.stockId}）有 ${rows.length} 檔可轉債`
          : `「${query.q}」找到 ${rows.length} 檔`;
  useTitle(title);
  // 標題和查詢框在靜態頁面裡，讀資料時就看得到
  useEffect(() => {
    document.querySelector('h1')!.textContent = title;
    document.querySelector<HTMLInputElement>('#q')!.value = query.q;
    // 「市價和理論價」屬於研究，選單跟著換
    const research = view === 'theory';
    document.querySelector(research ? '.holder a' : '.study a')!.removeAttribute('aria-current');
    document.querySelector(research ? '.study a' : '.holder a')!.setAttribute('aria-current', 'page');
  }, [title, query.q, view]);
  if (exactCode) return null;

  const delistedMatches = query.q !== '' && tab === 'all' ? count('delisted') : 0;

  const widest = Math.max(...rows.map(({ latest }) => Math.abs(latest.deviation ?? 0)), 0.01);
  // 數字條件。套用後留在網址裡，可以加到書籤
  const FILTERS = [
    ...(meta.hasBondQuotes ? [{ name: 'priceMax', label: '市價最多（每 100 元）', value: query.priceMax }, { name: 'premiumMax', label: '溢價率最多（%）', value: query.premiumMax }] : []),
    ...(hasTheory ? [{ name: 'deviationMax', label: '最多高於理論價（%）', value: query.deviationMax }] : []),
    { name: 'yearsMax', label: '離到期最多（年）', value: query.yearsMax },
  ];
  const filtering = query.secured !== null || FILTERS.some(({ value }) => value !== null);
  const ignored = FILTERS.filter(({ name }) => errors.includes(name));
  const clear = { priceMax: '', premiumMax: '', deviationMax: '', yearsMax: '', secured: '' };
  const applyFilters = (event: Event) => {
    event.preventDefault();
    const form = new FormData(event.target as HTMLFormElement);
    go(linkWith(Object.fromEntries([...FILTERS.map(({ name }) => name), 'secured'].map((name) => [name, String(form.get(name) ?? '').trim()]))));
  };
  const NOTES: Record<View, string> = {
    payback: '金額以一張計，面額 10 萬元。能不能拿回來，要看公司付不付得出錢。',
    convert: meta.hasBondQuotes
      ? '一張換成股票的價值會跟著股價變動。溢價率是負的，代表市價比換成股票的價值低。'
      : '轉換價在發行後可能調整過，所以這裡只是粗略比較，不能當成現在換股的價值。',
    theory: '理論價是模型算的，不是公平價格，也可能是模型錯了。中間的直線是理論價，橫條往左代表市價較低。',
    all: '各欄的意思和其他檢視相同。理論價和市價差多少是模型算的，不是公平價格。',
  };

  return (
    <>
      {query.q !== '' && <p class="after"><a href={to('/bonds')}>不查「{query.q}」了，看全部可轉債</a></p>}

      {
        !meta.hasBondQuotes && (
          <p class="missing">
            目前還沒有可轉債的市價和理論價，也沒有轉換價的調整紀錄。<a href={to('/about#missing')}>為什麼沒有</a>
          </p>
        )
      }

      <section class="panel" aria-label="可轉債列表">
      <div class="choose">
        <ul class="tabs switch-view" aria-label="想知道什麼">
          {views.map((name) => <li><a href={linkWith({ view: name === 'payback' ? '' : name, sort: '', dir: '', tab: (VIEWS[name].tabs as readonly Tab[]).includes(tab) && tab !== 'all' ? tab : '' })} aria-current={name === view ? 'true' : undefined}>{VIEWS[name].label}</a></li>)}
        </ul>
        <div class="switch-row">
          <span id="tab">分類</span>
          <ul class="switch" aria-labelledby="tab">
            {tabs.filter((name) => name === tab || name === 'all' || count(name) > 0).map((name) => <li><a href={linkWith({ tab: name === 'all' ? '' : name })} aria-current={name === tab ? 'true' : undefined}>{TABS[name].label} {count(name)}</a></li>)}
          </ul>
        </div>
        <details open={filtering || ignored.length > 0}>
          <summary>用數字篩選</summary>
          <form class="filters" method="get" onSubmit={applyFilters}>
            {FILTERS.map(({ name, label, value }) => <label>{label}<input name={name} type="text" inputmode="decimal" autocomplete="off" value={value ?? ''} /></label>)}
            <label>
              擔保
              <select name="secured">
                <option value="" selected={query.secured === null}>都可以</option>
                <option value="yes" selected={query.secured === 'yes'}>有擔保</option>
                <option value="no" selected={query.secured === 'no'}>沒有擔保</option>
              </select>
            </label>
            <button type="submit">套用</button>
            {filtering && <a href={linkWith(clear)}>清除條件</a>}
          </form>
          {ignored.length > 0 && <p class="near after">「{ignored.map(({ label }) => label).join('」「')}」不是數字，已經忽略。</p>}
        </details>
      </div>

      {
        delistedMatches > 0 && (
          <p>
            另外有 {delistedMatches} 檔已經下櫃。<a href={linkWith({ tab: 'delisted' })}>看已下櫃的</a>
          </p>
        )
      }

      {
        rows.length === 0 ? (
          <p>
            {filtering ? '沒有符合這些條件的債券，可以放寬數字或清除條件。' : query.q === '' ? '目前沒有這一類的債券。' : '請檢查代號或名稱。這裡只收公開發行的可轉債，不收私募債，也不收交換公司債（換成別家公司股票的公司債）。'}
          </p>
        ) : (
          <>
            <p class="small muted">共 {rows.length} 檔，{TABS[tab].hint}。點欄位名稱可以排序。{view === 'all' && '往右捲可以看到全部欄位。'}</p>
            <div class="scroll" tabindex={view === 'all' ? 0 : undefined} role="region" aria-label="可轉債的表格">
              <table class={`view-${view}`}>
                <thead>
                  <tr>
                    <th scope="col" aria-sort={nameOrder ?? undefined}>
                      <a href={linkWith({ sort: 'code', dir: nameOrder === 'ascending' ? 'desc' : '' })}>債券</a>
                      {nameOrder && <span aria-hidden="true">{nameOrder === 'ascending' ? '↑' : '↓'}</span>}
                    </th>
                    {columns.map(({ key, label, unit, numeric, phone, model }) => {
                      const order = arrow(key);
                      return (
                        <th scope="col" class={cx([{ num: numeric, 'wide-only': !phone && view !== 'all' }, `col-${key}`])} aria-sort={order ?? undefined}>
                          <a href={linkWith({ sort: key, dir: order === 'ascending' ? 'desc' : '' })}>{label}</a>
                          {order && <span aria-hidden="true">{order === 'ascending' ? '↑' : '↓'}</span>}
                          {model && <DemoTag />}
                          {unit && <small>{unit}</small>}
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((item) => {
                    const { bond, latest } = item;
                    const { back, days } = of(item);
                    return (
                      <tr key={bond.code}>
                        <th scope="row">
                          <a href={to(`/cb/${bond.code}${view === 'theory' ? '/research' : ''}`)}>{bond.name}</a>
                          <div class="small muted">{bond.code}</div>
                        </th>
                        {columns.map((column) => {
                          const detail = column.detail?.(item);
                          return (
                            <td class={cx([{ num: column.numeric, 'wide-only': !column.phone && view !== 'all' }, `col-${column.key}`])}>
                              {column.draw === 'gap' && view === 'theory' && latest.deviation !== null && (
                                <span class="gap" aria-hidden="true">
                                  <i style={{ width: `${(Math.abs(latest.deviation) / widest) * 50}%`, [latest.deviation < 0 ? 'right' : 'left']: '50%' }} />
                                </span>
                              )}
                              <span class="value">
                                {column.key === 'date' && bond.delistedDate ? `${bond.delistedDate} 下櫃` : column.text(item)}
                                {detail && !(column.key === 'date' && bond.delistedDate) && <small class="muted"><span class={cx([{ near: column.key === 'date' && days !== null && days >= 0 && isNear({ kind: back.kind === 'put' ? 'put' : 'maturity', days }) }])}>{detail}</span></small>}
                              </span>
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p class="small muted after">{NOTES[view]}{view === 'payback' && meta.hasBondQuotes && <span class="wide-only">「照市價買進放到那天」沒有扣掉手續費和稅。</span>}<a href={to(view === 'theory' ? '/about#research' : '/about#holder')}>怎麼算</a></p>
          </>
        )
      }
      </section>
    </>
  );
}
