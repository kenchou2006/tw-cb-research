// 把 mock/ 裡的靜態草稿拍成電腦與手機截圖，並檢查有沒有左右溢出。
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync, readdirSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
const out = 'mock-shots'; mkdirSync(out, { recursive: true });
const chrome = spawn('google-chrome', ['--headless=new', '--no-sandbox', '--hide-scrollbars', '--remote-debugging-port=9333', `--user-data-dir=${mkdtempSync(join(tmpdir(), 'c-'))}`, 'about:blank'], { stdio: 'ignore' });
let url; for (let i = 0; i < 100 && !url; i++) { try { url = (await (await fetch('http://127.0.0.1:9333/json')).json()).find((p) => p.type === 'page')?.webSocketDebuggerUrl; } catch {} await new Promise((r) => setTimeout(r, 200)); }
const ws = new WebSocket(url); await new Promise((r) => ws.addEventListener('open', r, { once: true }));
let id = 0; const wait = new Map(); ws.addEventListener('message', ({ data }) => { const m = JSON.parse(data); if (m.id) { wait.get(m.id)(m.result); wait.delete(m.id); } });
const send = (method, params = {}) => new Promise((r) => { wait.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
for (const file of readdirSync('mock').filter((f) => f.endsWith('.html')))
  for (const [name, width, height, scale] of [['電腦', 1366, 820, 1], ['手機', 390, 780, 2]]) {
    await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: scale, mobile: width < 500 });
    await send('Page.navigate', { url: 'file://' + resolve('mock', file) }); await new Promise((r) => setTimeout(r, 900));
    const { result } = await send('Runtime.evaluate', { expression: 'JSON.stringify([document.documentElement.scrollWidth, document.documentElement.scrollHeight])' });
    const [w, h] = JSON.parse(result.value); console.log(file, name, w, h, w > width ? '左右溢出' : 'ok');
    await send('Emulation.setDeviceMetricsOverride', { width, height: Math.max(h, height), deviceScaleFactor: scale, mobile: width < 500 });
    const { data } = await send('Page.captureScreenshot', { format: 'png' });
    writeFileSync(join(out, `${file.replace('.html', '')}_${name}.png`), Buffer.from(data, 'base64'));
  }
chrome.kill(); process.exit(0);
