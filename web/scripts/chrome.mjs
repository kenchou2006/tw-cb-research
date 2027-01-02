// 透過 DevTools 協定操作系統的 Chrome，不需要另外安裝套件
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export const WIDTHS = { 電腦: 1280, 手機: 390 };

/** 檢查時發現的問題，最後一起列出 */
export const problems = [];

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
/** DevTools 事件的名稱與處理方式 */
export const listeners = new Map();
socket.addEventListener('message', ({ data }) => {
  const message = JSON.parse(data);
  if (message.id) {
    const { resolve, reject } = waiting.get(message.id);
    waiting.delete(message.id);
    if (message.error) reject(new Error(message.error.message));
    else resolve(message.result);
  } else if (message.method === 'Runtime.exceptionThrown') {
    problems.push(`網頁程式錯誤：${message.params.exceptionDetails.text}`);
  } else listeners.get(message.method)?.(message.params);
});
export const send = (method, params = {}) =>
  new Promise((resolve, reject) => {
    waiting.set(++id, { resolve, reject });
    socket.send(JSON.stringify({ id, method, params }));
  });
export const evaluate = async (expression) => (await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })).result.value;

await send('Page.enable');
await send('Runtime.enable');

export const setWidth = (width) =>
  send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: width < 600 ? 2 : 1, mobile: width < 600 });

/** 重複執行網頁裡的條件，直到成立；超過時間回傳 false */
export async function until(condition, ms = 10_000) {
  for (const end = Date.now() + ms; Date.now() < end; await new Promise((resolve) => setTimeout(resolve, 50))) {
    if (await evaluate(`Boolean(${condition})`)) return true;
  }
  return false;
}

/** 開啟網頁，等資料與字型都好了，回傳 HTTP 狀態。頁尾的資料日期最後才填入，有了就代表內容畫好了 */
export async function open(url) {
  const loaded = new Promise((resolve) => listeners.set('Page.loadEventFired', resolve));
  await send('Page.navigate', { url });
  await loaded;
  await until(`!document.querySelector('footer') || document.querySelector('footer p')?.textContent || document.querySelector('.failed')`);
  // 內容畫好後才會開始讀字型和接上點擊的程式，所以先等兩格
  return evaluate(`new Promise((done) => requestAnimationFrame(() => setTimeout(() => requestAnimationFrame(() => setTimeout(done, 50)))))
    .then(() => document.fonts.ready).then(() => performance.getEntriesByType('navigation')[0].responseStatus)`);
}

/** 頁面比畫面寬多少 */
export const overflow = () => evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth');

export function finish(summary) {
  socket.close();
  chrome.kill();
  for (const problem of problems) console.error(problem);
  console.log(`${summary}，問題 ${problems.length} 個`);
  process.exitCode = problems.length > 0 && !process.env.ALLOW_PROBLEMS ? 1 : 0;
}
