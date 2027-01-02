// 用示範資料執行的網站，逐頁截圖並檢查手機版沒有左右溢出。
// 用法：node scripts/screenshots.mjs <網站網址> <輸出資料夾>
// 直接透過 DevTools 協定操作系統的 Chrome，不需要另外安裝套件。
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [site, output] = process.argv.slice(2);
const PAGES = {
  '01_首頁': '/',
  '02_列表_拿回本金': '/bonds',
  '03_列表_換成股票': '/bonds?view=convert',
  '04_列表_市價和理論價': '/bonds?view=theory',
  '05_查一家公司': '/bonds?q=D01',
  '06_個別_賣回前': '/cb/DEMO01?cost=98.5',
  '07_個別_贖回中': '/cb/DEMO05',
  '08_個別_停止轉換': '/cb/DEMO04?cost=5000',
  '09_個別_市價和理論價': '/cb/DEMO04/research',
  '10_個別_改變假設': '/cb/DEMO04/scenario?stock=0.1',
  '11_個別_和股票比': '/cb/DEMO04/compare',
  '12_日期表': '/calendar',
  '13_研究結果': '/research',
  '14_方法與資料': '/about',
};
const WIDTHS = { 電腦: 1280, 手機: 390 };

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
  await send('Page.navigate', { url: new URL(path, site).href });
  await loaded;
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
for (const path of Object.values(PAGES)) {
  await open(path, 320);
  const overflow = await evaluate(`document.querySelectorAll('details').forEach((item) => (item.open = true)),
    document.documentElement.scrollWidth - document.documentElement.clientWidth`);
  if (overflow > 0) problems.push(`${path} 在寬度 320 全部展開後溢出 ${overflow}`);
}

socket.close();
chrome.kill();
for (const problem of problems) console.error(problem);
console.log(`截圖 ${Object.keys(WIDTHS).length * Object.keys(PAGES).length} 張，問題 ${problems.length} 個`);
process.exitCode = problems.length > 0 && !process.env.ALLOW_PROBLEMS ? 1 : 0;
