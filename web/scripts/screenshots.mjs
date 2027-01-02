// 用示範資料執行的網站，逐頁截圖並檢查手機版沒有左右溢出。
// 用法：node scripts/screenshots.mjs <網站網址> <輸出資料夾>
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { evaluate, finish, open, overflow, problems, send, setWidth, WIDTHS } from './chrome.mjs';

const [site, output] = process.argv.slice(2);
const PAGES = {
  '01_首頁': '/',
  '02_列表_拿回本金': '/bonds',
  '03_列表_換成股票': '/bonds?view=convert',
  '04_列表_市價和理論價': '/bonds?view=theory',
  '05_查一家公司': '/bonds?q=D01',
  '15_列表_全部欄位和篩選': '/bonds?view=all&yearsMax=2',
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

mkdirSync(output, { recursive: true });

async function visit(path, width) {
  await setWidth(width);
  const status = await open(site + path);
  if (status !== 200) problems.push(`${path} 回應 ${status}`);
  const extra = await overflow();
  if (extra > 0) problems.push(`${path} 在寬度 ${width} 溢出 ${extra}`);
}

for (const [device, width] of Object.entries(WIDTHS)) {
  for (const [name, path] of Object.entries(PAGES)) {
    await visit(path, width);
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
  await visit(path, 320);
  await evaluate(`document.querySelectorAll('details').forEach((item) => (item.open = true))`);
  const extra = await overflow();
  if (extra > 0) problems.push(`${path} 在寬度 320 全部展開後溢出 ${extra}`);
}

finish(`截圖 ${Object.keys(WIDTHS).length * Object.keys(PAGES).length} 張`);
