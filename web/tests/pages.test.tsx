// @vitest-environment jsdom
// 用示範資料在瀏覽器環境畫出每一頁，資料經過真正的 Worker 程式
import { render } from 'hono/jsx/dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Models, Sources } from '../src/app/about';
import { Bond } from '../src/app/bond';
import { BondResearch, loadBondResearch } from '../src/app/bond-research';
import { Bonds } from '../src/app/bonds';
import { Calendar } from '../src/app/calendar';
import { Compare, loadCompare } from '../src/app/compare';
import { Home } from '../src/app/home';
import { loadBond, loadMarket, loadMeta, start } from '../src/app/page';
import { loadResearch, Research } from '../src/app/research';
import { loadScenario, Scenario } from '../src/app/scenario';
import worker from '../src/worker';
import { demoRepository } from '../src/lib/demo-repository';

const $ = (selector: string) => document.querySelector<HTMLElement>(selector);
const text = (selector = '#app') => $(selector)!.textContent!;
/** 等到畫面不再變動。畫面在下一格才更新，再下一格才執行 useEffect */
async function settle() {
  let before;
  do {
    before = document.documentElement.outerHTML;
    await new Promise((resolve) => setTimeout(resolve, 50));
  } while (document.documentElement.outerHTML !== before);
}

/** 先放好靜態外框（和 Layout.astro 相同的部分），再執行那一頁的程式 */
async function open(url: string) {
  history.replaceState(null, '', `/twcb/demo${url}`);
  document.body.innerHTML = `<div id="notice"></div>
    <nav><ul class="holder"><li><a aria-current="page"></a></li></ul><ul class="study"><li><a></a></li></ul></nav>
    <h1></h1><input id="q">${url === '/about' ? '<div id="models"></div><div id="source-list"></div>' : '<div id="app"><p class="loading">正在讀取資料</p></div>'}
    <p id="data-date"></p>`;
  const [, first, , sub] = location.pathname.replace('/twcb/demo', '').split('/');
  if (first === '') start(loadMarket, { '#app': Home });
  else if (first === 'bonds') start(loadMarket, { '#app': Bonds });
  else if (first === 'calendar') start(loadMarket, { '#app': Calendar });
  else if (first === 'research') start(loadResearch, { '#app': Research });
  else if (first === 'about') start(loadMeta, { '#models': Models, '#source-list': Sources });
  else if (!sub) start(loadBond, { '#app': Bond });
  else if (sub === 'research') start(loadBondResearch, { '#app': BondResearch });
  else if (sub === 'scenario') start(loadScenario, { '#app': Scenario });
  else start(loadCompare, { '#app': Compare });
  await vi.waitFor(() => expect($('#data-date')!.textContent || $('.failed')).toBeTruthy(), { interval: 5 });
  await settle();
}

async function click(target: Element | null | undefined) {
  expect(target).toBeTruthy();
  target!.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
  await settle();
}
const link = (words: string) => [...document.querySelectorAll('#app a')].find((item) => item.textContent!.includes(words));
const back = async () => {
  history.back();
  await settle();
};

const fetchFromWorker = (path: string) =>
  Promise.resolve(worker.request(`https://zhiu.dev${path}`, {}, { ASSETS: { fetch: async () => new Response('沒有這一頁', { status: 404 }) } }));

beforeEach(() => vi.stubGlobal('fetch', vi.fn(fetchFromWorker)));
afterEach(() => {
  // 移除畫面，前一個測試的元件才不會繼續聽網址的變化
  for (const root of document.querySelectorAll<HTMLElement>('#app, #models, #source-list')) render(null, root);
  vi.restoreAllMocks();
});

const codes = (await demoRepository.listBonds()).map(({ bond }) => bond.code);
const PAGES = [
  '/', '/about', '/calendar', '/calendar?days=90&show=all', '/research',
  '/bonds', '/bonds?view=convert', '/bonds?view=theory&sort=deviation&dir=desc', '/bonds?view=all', '/bonds?tab=delisted', '/bonds?yearsMax=1&secured=yes', '/calendar?days=365&show=call', '/bonds?q=沒有這家',
  ...codes.flatMap((code) => ['', '/research', '/scenario', '/compare'].map((sub) => `/cb/${code}${sub}`)),
];

it.each(PAGES)('%s 畫得出來，連結都留在示範版', async (url) => {
  await open(url);
  expect($('.failed')).toBeNull();
  expect($('.loading')).toBeNull();
  expect(document.body.innerHTML).not.toMatch(/undefined|NaN|\[object/);
  expect(text('#notice')).toContain('示範資料');
  expect(text('#data-date')).toMatch(/^資料日期 \d{4}-\d\d-\d\d。/);
  for (const item of document.querySelectorAll('a[href]')) {
    const href = item.getAttribute('href')!;
    expect(href).toMatch(/^(https:\/\/|#|\?|\/twcb\/demo\/?($|[?#]|(bonds|calendar|research|about)($|[?#])|cb\/\w+(\/(research|scenario|compare))?($|[?#])))/);
  }
});

it('列表：切換檢視、篩選和排序都不重新載入，上一頁會回到原本的畫面', async () => {
  await open('/bonds');
  const requests = vi.mocked(fetch).mock.calls.length;
  const names = () => [...document.querySelectorAll('tbody th a')].map((item) => item.textContent);
  const original = names();
  expect(original.length).toBeGreaterThan(5);

  await click(link('一年內可以賣回'));
  expect(location.search).toBe('?tab=put');
  expect(names().length).toBeLessThan(original.length);
  expect(text('h1')).toBe('一年內可以賣回的可轉債');
  expect(link('一年內可以賣回')!.getAttribute('aria-current')).toBe('true');

  // 再點一次「債券」就反過來排
  await click(document.querySelector('thead th a'));
  const sorted = names();
  await click(document.querySelector('thead th a'));
  expect(names()).toEqual(sorted.toReversed());

  await click(link('市價和理論價'));
  expect($('.study a')!.getAttribute('aria-current')).toBe('page');
  await back();
  expect($('.study a')!.getAttribute('aria-current')).toBeNull();
  await back();
  await back();
  await back();
  expect(names()).toEqual(original);
  expect(vi.mocked(fetch).mock.calls.length).toBe(requests);
});

it('列表：用數字篩選，看不懂的數字說明已經忽略，清除後回到全部', async () => {
  await open('/bonds');
  const count = () => document.querySelectorAll('tbody tr').length;
  const all = count();
  const submit = async (name: string, value: string) => {
    ($(`[name=${name}]`) as HTMLInputElement).value = value;
    $('form.filters')!.dispatchEvent(new CustomEvent('submit', { bubbles: true, cancelable: true, detail: {} }));
    await settle();
  };
  await submit('priceMax', '100');
  expect(location.search).toBe('?priceMax=100');
  expect(count()).toBeLessThan(all);
  await click(link('清除條件'));
  expect(count()).toBe(all);
  await submit('yearsMax', '三年');
  expect(text()).toContain('「離到期最多（年）」不是數字');
  expect(count()).toBe(all);
});

it('全部欄位：三種檢視的欄位都在，沒有重複', async () => {
  await open('/bonds?view=all');
  const columns = [...document.querySelectorAll('thead th a')].map((item) => item.textContent);
  expect(new Set(columns).size).toBe(columns.length);
  for (const name of ['哪天拿回', '一張拿回', '溢價率', '理論價', '下一個期限', '離到期', '已經減少', '成交量']) expect(columns).toContain(name);
});

it('試算：改變假設後數字跟著變，全部改回不變後回到原本', async () => {
  await open('/cb/DEMO04/scenario');
  const before = text('h2');
  await click(link('+10%'));
  expect(location.search).toBe('?stock=0.1');
  expect(text('h2')).toMatch(/^股價漲 10%，理論價從 [\d.]+ 變成 [\d.]+/);
  await click(link('全部改回不變'));
  expect(text('h2')).toBe(before);
});

it('和股票比：換期間', async () => {
  await open('/cb/DEMO04/compare');
  const before = text();
  await click(document.querySelector('a[href="?range=3m"]'));
  expect(document.querySelector('a[href="?range=3m"]')!.getAttribute('aria-current')).toBe('true');
  expect(text()).not.toBe(before);
});

it('買價：報價和總價算出同樣的結果，看不懂時說明怎麼打', async () => {
  await open('/cb/DEMO01');
  const submit = async (value: string) => {
    $('#price')!.setAttribute('value', value);
    ($('#price') as HTMLInputElement).value = value;
    // Hono 會讀程式送出的 submit 事件的 detail
    $('form.field')!.dispatchEvent(new CustomEvent('submit', { bubbles: true, cancelable: true, detail: {} }));
    await settle();
    return text('.result');
  };
  const quoted = await submit('98.5');
  expect(quoted).toContain('98,500');
  expect(await submit('98500')).toBe(quoted);
  expect(await submit('abc')).toContain('看不懂「abc」');
  expect(location.pathname).toBe('/twcb/demo/cb/DEMO01');
});

it('沒有的債券說找不到，不說是網站出錯', async () => {
  await open('/cb/NOPE');
  expect(text()).toContain('找不到這檔債券');
  expect(text()).not.toContain('再試一次');
  expect(document.querySelector('meta[name=robots]')?.getAttribute('content')).toBe('noindex');
});

it.each([
  ['伺服器出錯', async () => new Response('{"error":"internal"}', { status: 500 })],
  ['連不上', async () => Promise.reject(new TypeError('Failed to fetch'))],
  ['回應的不是資料', async () => new Response('<html>', { status: 200 })],
])('%s時說明讀不到，不顯示任何數字，重試後恢復', async (_, fail) => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.mocked(fetch).mockImplementation(fail);
  await open('/cb/DEMO01');
  expect(text()).toContain('資料暫時讀不到');
  expect(text()).not.toMatch(/\d/);
  expect(text('#notice')).toBe('');
  expect(text('#data-date')).toBe('');

  vi.mocked(fetch).mockImplementation(fetchFromWorker as typeof fetch);
  await click($('.failed button'));
  await vi.waitFor(() => expect($('#data-date')!.textContent).not.toBe(''));
  expect($('.failed')).toBeNull();
  expect(text()).toContain('DEMO01');
});

it('假日沒有新行情時，剩餘天數仍從今天算起，不是從行情日期算起', async () => {
  vi.mocked(fetch).mockImplementation((async (path: string) => {
    const body = await (await fetchFromWorker(path)).json();
    return Response.json({ ...body, meta: { ...body.meta, today: '2027-01-02' } });
  }) as typeof fetch);
  await open('/cb/DEMO01');
  expect(text()).toContain('還有 13 天');
  expect(text()).not.toContain('還有 16 天');
  await open('/');
  expect(text()).toContain('1 月 15 日（五）13 天');
});

it('還沒接資料庫時說明沒有真實資料，不說是出錯，並連到示範版', async () => {
  vi.mocked(fetch).mockImplementation(((path: string) => fetchFromWorker(path.replace('/twcb/demo/', '/twcb/'))) as typeof fetch);
  await open('/bonds');
  expect(text()).toContain('還沒有真實資料');
  expect(text()).not.toContain('再試一次');
  expect(text('#notice')).toBe('');
  expect(link('先看示範版')).toBeTruthy();
});
