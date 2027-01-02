// 找出在 320 寬時超出畫面的元素
import { evaluate, finish, open, setWidth } from './new/web/scripts/chrome.mjs';
await setWidth(320);
for (const path of ['/', '/cb/DEMO01', '/cb/DEMO05', '/cb/DEMO04/research', '/cb/DEMO06', '/cb/DEMO11']) {
  await open('http://localhost:4321/twcb/demo' + path);
  console.log(path, await evaluate(`JSON.stringify([...document.querySelectorAll('body *')].filter((e) => e.getBoundingClientRect().right > innerWidth + 0.5 && !e.closest('.scroll')).slice(0, 8).map((e) => e.tagName + '.' + (e.className.baseVal ?? e.className) + ' ' + Math.round(e.getBoundingClientRect().right) + ' ' + e.textContent.slice(0, 30)))`));
}
finish('完成');
