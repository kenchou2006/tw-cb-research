// 在真正的瀏覽器裡檢查示範版：連結、網址、操作和讀不到資料時的說明；再檢查還沒接資料庫的正式版。
// 用法：node scripts/check-site.mjs <示範版網址，例如 http://localhost:8787/twcb/demo>
import { evaluate, finish, listeners, open, overflow, problems, send, setWidth, until, WIDTHS } from './chrome.mjs';

const site = process.argv[2];
const { origin, pathname: base } = new URL(site);
/** 正式版的網址 */
const main = base.replace(/\/demo$/, '');
let checks = 0;
const check = (name, passed, detail = '') => {
  checks++;
  console.log(`${passed ? '✓' : '✗'} ${name}${passed || !detail ? '' : `：${detail}`}`);
  if (!passed) problems.push(name);
};
const text = (selector) => evaluate(`document.querySelector(${JSON.stringify(selector)})?.textContent ?? ''`);

// 網址：不在 /twcb 底下的一律不處理，結尾斜線只有一種寫法。正式版和示範版相同
const visit = async (path) => {
  const response = await fetch(origin + path, { redirect: 'manual' });
  const location = response.headers.get('location');
  return location ? `${response.status} ${new URL(location, origin + path).href.slice(origin.length)}` : String(response.status);
};
const PATHS = (base) => [
  [base, `307 ${base}/`],
  [`${base}/`, '200'],
  [`${base}/?utm_source=x`, '200'],
  [`${base}/bonds`, '200'],
  [`${base}/bonds/`, `307 ${base}/bonds`],
  [`${base}/bonds/?tab=put`, `307 ${base}/bonds?tab=put`],
  [`${base}/calendar`, '200'],
  [`${base}/research`, '200'],
  [`${base}/about`, '200'],
  [`${base}/cb/DEMO01`, '200'],
  [`${base}/cb/DEMO01/`, `301 ${base}/cb/DEMO01`],
  // 建置之後才發行的債券
  [`${base}/cb/99991`, '200'],
  [`${base}/cb/99991/research`, '200'],
  [`${base}/nope`, '404'],
  [`${base}/cb/DEMO01/nope`, '404'],
  [`${base}x`, '404'],
];
for (const [path, expected] of [
  ...PATHS(main),
  ...PATHS(base),
  [`${base}/api/bonds/NOPE`, '404'],
  [`${main}/api/bonds`, '503'],
  ['/', '404'],
  ['/bonds', '404'],
  ['/api/bonds', '404'],
]) {
  const actual = await visit(path);
  check(`${path} 回應 ${expected}`, actual === expected, actual);
}

// 從首頁開始，走過每一個站內連結
await send('Network.enable');
const requested = new Map();
listeners.set('Network.responseReceived', ({ response }) => requested.set(response.url, response.status));
await setWidth(WIDTHS.電腦);
const pages = new Map();
const queue = [`${site}/`];
const seen = new Set(queue);
const anchors = [];
const before = problems.length;
while (queue.length > 0) {
  const url = queue.shift();
  const status = await open(url);
  const page = await evaluate(`({
    ids: [...document.querySelectorAll('[id]')].map(({ id }) => id),
    links: [...document.querySelectorAll('a[href]')].map(({ href }) => href),
    forms: [...document.forms].map(({ action }) => action),
    failed: document.querySelector('.failed') !== null,
  })`);
  pages.set(url, page);
  if (status !== 200 || page.failed) problems.push(`${url}：回應 ${status}${page.failed ? '，讀不到資料' : ''}`);
  for (const href of [...page.links, ...page.forms]) {
    const link = new URL(href);
    if (link.origin !== origin) continue;
    if (link.pathname !== base && !link.pathname.startsWith(`${base}/`)) problems.push(`${url} 連到 ${link.pathname}，不在 ${base} 底下`);
    const target = link.href.replace(/#.*/, '');
    if (link.hash) anchors.push([url, target, decodeURIComponent(link.hash.slice(1))]);
    // 列表的篩選與排序組合很多，走過一層就夠了；手機和電腦共用同一組連結
    if (seen.has(target) || (link.search && url.includes('?'))) continue;
    seen.add(target);
    queue.push(target);
  }
}
check(`走過 ${pages.size} 個網址，都打得開`, problems.length === before);
const lost = anchors.filter(([, target, id]) => pages.has(target) && !pages.get(target).ids.includes(id));
check('連到段落的連結，段落都存在', lost.length === 0, lost.slice(0, 5).join('；'));
const bad = [...requested].filter(([url, status]) => url.startsWith(origin) && (status >= 400 || !new URL(url).pathname.startsWith(`${base}/`)) && !url.endsWith('/favicon.ico'));
check(`網頁讀取的 ${requested.size} 個檔案和資料都在 ${base}/ 底下`, bad.length === 0, bad.slice(0, 5).join('；'));

/** 真的用滑鼠點（手機寬度時用手指） */
async function press(selector, words = '') {
  const box = await evaluate(`(() => {
    const item = [...document.querySelectorAll(${JSON.stringify(selector)})].find((item) => item.textContent.includes(${JSON.stringify(words)}) && item.getClientRects().length > 0);
    if (!item) return null;
    item.scrollIntoView({ block: 'center' });
    // 連結可能折成兩行，點第一行才一定點得到
    const { x, y, width, height } = item.getClientRects()[0];
    return { x: x + width / 2, y: y + height / 2 };
  })()`);
  if (!box) throw new Error(`找不到 ${selector} ${words}`);
  for (const type of ['mousePressed', 'mouseReleased']) await send('Input.dispatchMouseEvent', { type, ...box, button: 'left', clickCount: 1 });
  return box;
}
/** 按 Enter 時要附上字元，瀏覽器才會送出表單 */
const key = async (name, code, text) => {
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: name, code: name, windowsVirtualKeyCode: code, text });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: name, code: name, windowsVirtualKeyCode: code });
};
const mark = () => evaluate('window.stay = true');
const stayed = () => evaluate('window.stay === true');
const rows = `document.querySelectorAll('#app tbody tr').length`;

for (const [device, width] of Object.entries(WIDTHS)) {
  const on = (name) => `${device}：${name}`;
  await setWidth(width);

  await open(`${site}/bonds`);
  await mark();
  const all = await evaluate(rows);
  await press('#app .switch a', '一年內可以賣回');
  check(on('列表篩選後只剩符合的，標題跟著換'), (await until(`document.querySelector('h1').textContent === '一年內可以賣回的可轉債'`)) && (await evaluate(rows)) < all);
  await press('#app .switch-view a', '換成股票');
  check(on('列表換檢視'), await until(`location.search.includes('view=convert') && document.querySelector('#app table.view-convert')`));
  await evaluate('history.back()');
  await until(`document.querySelector('#app table.view-payback')`);
  await evaluate('history.back()');
  check(on('按上一頁回到全部'), (await until(`${rows} === ${all}`)) && (await stayed()));
  await press('#app thead a', '債券');
  check(on('列表排序'), await until(`document.querySelector('#app thead th[aria-sort]')?.textContent.startsWith('債券')`));
  check(on('列表操作後沒有溢出'), (await overflow()) <= 0);
  await press('#app details summary', '用數字篩選');
  await press('#app [name=yearsMax]');
  await send('Input.insertText', { text: '1' });
  await key('Enter', 13, '\r');
  check(on('列表用數字篩選'), (await until(`location.search.includes('yearsMax=1') && ${rows} < ${all}`)) && (await stayed()), await evaluate('location.href'));
  await press('#app .filters a', '清除條件');
  check(on('清除篩選後回到全部'), await until(`${rows} === ${all}`));

  await open(`${site}/`);
  await press('#q');
  await send('Input.insertText', { text: 'demo04' });
  await key('Enter', 13, '\r');
  check(on('查債券代號會直接到那一檔'), await until(`location.pathname === '${base}/cb/DEMO04' && document.querySelector('#data-date')?.textContent`), await evaluate('location.href'));

  await open(`${site}/cb/DEMO01`);
  await mark();
  await press('#price');
  await send('Input.insertText', { text: '98.5' });
  await key('Enter', 13, '\r');
  check(on('輸入買價後算出結果'), (await until(`document.querySelector('.result')?.textContent.includes('98,500')`)) && (await stayed()), await evaluate(`location.href + ' 輸入框：' + document.querySelector('#price')?.value + ' 結果：' + document.querySelector('.result')?.textContent + ' 沒有重新載入：' + window.stay`));

  await open(`${site}/cb/DEMO04/scenario`);
  await mark();
  await press('#app .options a', '+10%');
  check(on('試算換假設'), (await until(`document.querySelector('#app .try h2').textContent.startsWith('股價漲 10%')`)) && (await stayed()), await text('#app .try h2'));
  check(on('試算後沒有溢出'), (await overflow()) <= 0);

  await open(`${site}/cb/DEMO04/compare`);
  await mark();
  await press('#app .switch a[href="?range=3m"]');
  check(on('和股票比換期間'), (await until(`document.querySelector('a[href="?range=3m"]').getAttribute('aria-current') === 'true'`)) && (await stayed()));
  const shown = `[...document.querySelectorAll('.line-chart')].filter((item) => item.getClientRects().length > 0)`;
  check(on('走勢圖只顯示一種尺寸'), (await evaluate(`new Set(${shown}.map((item) => item.className)).size`)) === 1);
  const tip = `${shown}[0].querySelector('.tooltip')`;
  await press('.line-chart svg');
  check(on('點走勢圖會顯示那一天'), await until(`!${tip}.hidden && /\\d{4}-\\d\\d-\\d\\d/.test(${tip}.textContent)`));
  const day = await evaluate(`${tip}.textContent`);
  await key('ArrowLeft', 37);
  check(on('左右鍵換一天'), await until(`${tip}.textContent !== ${JSON.stringify(day)}`));
  check(on('提示框沒有超出畫面'), (await overflow()) <= 0);

  check(on('不存在的債券說找不到'), (await open(`${site}/cb/NOPE`)) === 200 && (await text('#app')).includes('找不到這檔債券'));
  check(on('不存在的網址有說明'), (await open(`${site}/nope`)) === 404 && (await text('main')).length > 10);

  // 讀不到資料
  await send('Network.setBlockedURLs', { urls: [`*${base}/api/*`] });
  await send('Network.setCacheDisabled', { cacheDisabled: true });
  await open(`${site}/cb/DEMO01`);
  check(on('讀不到資料時說明原因，沒有數字，也沒有示範資料'), (await text('#app')).includes('資料暫時讀不到') && !/\d|示範/.test(await text('#app')) && (await text('#notice')) === '', await text('#app'));
  await send('Network.setBlockedURLs', { urls: [] });
  await press('.failed button');
  check(on('按再試一次後恢復'), await until(`document.querySelector('#data-date').textContent && document.querySelector('#app .headline')`));
  await send('Network.setCacheDisabled', { cacheDisabled: false });
}

// 正式版還沒接資料庫：說明沒有真實資料，不出現任何示範內容，並連到示範版
for (const [device, width] of Object.entries(WIDTHS)) {
  await setWidth(width);
  for (const path of ['/', '/bonds', '/calendar', '/research', '/about', '/cb/DEMO01', '/cb/DEMO01/research', '/cb/DEMO01/scenario', '/cb/DEMO01/compare']) {
    const status = await open(`${origin}${main}${path}`);
    const body = await text('main');
    check(`${device}：${main}${path} 說明還沒有真實資料`, status === 200 && body.includes('還沒有真實資料') && !/虛構|DEMO/.test(body) && (await text('#notice')) === '' && (await overflow()) <= 0, body.trim().slice(0, 80));
  }
  await press('.failed a', '示範版');
  check(`${device}：從正式版可以到示範版`, await until(`location.pathname === '${base}/' && document.querySelector('.demo-bar')`), await evaluate('location.href'));
}

finish(`檢查 ${checks} 項`);
