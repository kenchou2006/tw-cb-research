// 用示範資料執行的網站，逐頁截圖並檢查手機版沒有左右溢出。
// 用法：node scripts/screenshots.mjs <網站網址> <輸出資料夾>
// 直接透過 DevTools 協定操作系統的 Chrome，不需要另外安裝套件。
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [site, output] = process.argv.slice(2);
const MODE = process.argv[4];
const PAGES = MODE === 'nodata'
  ? { 首頁: '/', 列表: '/bonds', 列表_換股: '/bonds?view=convert', 個別: '/cb/DEMO01?cost=98.5', 個別_研究: '/cb/DEMO01/research', 改變假設: '/cb/DEMO01/scenario', 和股票比: '/cb/DEMO01/compare', 研究結果: '/research', 方法: '/about', 日期表: '/calendar' }
  : { 首頁: '/', 個別: '/cb/DEMO05', 個別_研究: '/cb/DEMO04/research', 研究結果: '/research', 查無: '/bonds?q=9999', 找不到頁面: '/cb/NOPE', 已下櫃: '/cb/DEMO11', 沒成交: '/cb/DEMO06/research', 全部事件: '/calendar?days=365&show=all', 下櫃列表: '/bonds?tab=delisted' };
const WIDTHS = MODE === 'nodata' ? { 電腦: 1280, 手機: 390 } : { 電腦: 1280 };

mkdirSync(output, { recursive: true });
const port = 9333;
const chrome = spawn(
  process.env.CHROME ?? 'google-chrome',
  ['--headless=new', '--no-sandbox', '--hide-scrollbars', `--remote-debugging-port=${port}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), 'chrome-'))}`, 'about:blank'],
  { stdio: ['ignore', 'ignore', 'inherit'] },
);
chrome.on('exit', (code) => code && console.error(`Chrome 結束，代碼 ${code}`));

async function connect() {
  for (let i = 0; i < 200; i++) {
    try {
      const pages = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
      const page = pages.find(({ type }) => type === 'page');
      if (page) return page.webSocketDebuggerUrl;
    } catch {
      // Chrome 還沒準備好
    }
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error('連不上 Chrome');
}

const socket = new WebSocket(await connect());
await new Promise((resolve) => socket.addEventListener('open', resolve, { once: true }));
let id = 0;
const waiting = new Map();
const listeners = new Map();
socket.addEventListener('message', ({ data }) => {
  const message = JSON.parse(data);
  if (message.id) {
    const { resolve, reject } = waiting.get(message.id);
    waiting.delete(message.id);
    if (message.error) reject(new Error(message.error.message));
    else resolve(message.result);
  } else if (message.method === 'Runtime.exceptionThrown') {
    problems.push(`網頁程式錯誤：${message.params.exceptionDetails.text}`);
  } else listeners.get(message.method)?.();
});
const send = (method, params = {}) =>
  new Promise((resolve, reject) => {
    waiting.set(++id, { resolve, reject });
    socket.send(JSON.stringify({ id, method, params }));
  });
const evaluate = async (expression) => (await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })).result.value;

const problems = [];
async function open(path, width) {
  await send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: width < 600 ? 2 : 1, mobile: width < 600 });
  const loaded = new Promise((resolve) => listeners.set('Page.loadEventFired', resolve));
  await send('Page.navigate', { url: site + path });
  await loaded;
  // 資料讀完後才會填入資料日期
  for (let i = 0; i < 200 && !(await evaluate(`Boolean(!document.querySelector('footer') || document.querySelector('footer p')?.textContent || document.querySelector('.failed'))`)); i++) await new Promise((resolve) => setTimeout(resolve, 50));
  const { status, content, view } = await evaluate(`document.fonts.ready.then(() => ({
    status: performance.getEntriesByType('navigation')[0].responseStatus,
    content: document.documentElement.scrollWidth,
    view: document.documentElement.clientWidth,
  }))`);
  if (status !== 200) problems.push(`${path} 回應 ${status}`);
  if (content > view) problems.push(`${path} 在寬度 ${width} 溢出：內容 ${content}`);
}

await send('Page.enable');
await send('Runtime.enable');
if (MODE === 'dark') await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'dark' }] });
for (const [device, width] of Object.entries(WIDTHS)) {
  for (const [name, path] of Object.entries(PAGES)) {
    await open(path, width);
    const { cssContentSize } = await send('Page.getLayoutMetrics');
    const { data } = await send('Page.captureScreenshot', {
      captureBeyondViewport: true,
      clip: { x: 0, y: 0, width, height: Math.ceil(cssContentSize.height), scale: 1 },
    });
    writeFileSync(join(output, `${name}_${device}.png`), Buffer.from(data, 'base64'));
  }
}
// 最窄的手機，以及全部展開後
if (MODE !== 'dark') for (const path of Object.values(PAGES)) {
  await open(path, 320);
  const overflow = await evaluate(`document.querySelectorAll('details').forEach((item) => (item.open = true)),
    document.documentElement.scrollWidth - document.documentElement.clientWidth`);
  if (overflow > 0) problems.push(`${path} 在寬度 320 全部展開後溢出 ${overflow}`);
}

if (MODE === 'dark') {
  // 只用鍵盤走一遍，記下每一站
  for (const path of ['/', '/bonds', '/cb/DEMO01', '/cb/DEMO04/research']) {
    await open(path, 1280);
    const stops = [];
    for (let i = 0; i < 26; i++) {
      for (const type of ['keyDown', 'keyUp']) await send('Input.dispatchKeyEvent', { type, key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
      stops.push(await evaluate(`(() => { const e = document.activeElement; const s = getComputedStyle(e); const r = e.getBoundingClientRect(); return e.tagName + ':' + (e.getAttribute('aria-label') ?? e.textContent ?? '').trim().slice(0, 16) + (s.outlineStyle === 'none' ? ' [看不到焦點]' : '') + (r.top < 34 && r.bottom > 0 && e.className !== 'skip' ? ' [被上方橫條蓋住]' : ''); })()`));
    }
    console.log(path, stops.join(' > '));
  }
  // 點擊範圍與文字大小
  for (const path of ['/', '/bonds', '/cb/DEMO01', '/calendar']) {
    await open(path, 390);
    console.log(path, '過小的文字', await evaluate(`[...new Set([...document.querySelectorAll('main *')].filter((e) => e.childNodes.length && [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()) && parseFloat(getComputedStyle(e).fontSize) < 13).map((e) => e.textContent.trim().slice(0, 12)))].join('、') || '沒有'`));
  }
}
socket.close();
chrome.kill();
for (const problem of problems) console.error(problem);
console.log(`截圖 ${Object.keys(WIDTHS).length * Object.keys(PAGES).length} 張，問題 ${problems.length} 個`);
process.exitCode = problems.length > 0 && !process.env.ALLOW_PROBLEMS ? 1 : 0;
