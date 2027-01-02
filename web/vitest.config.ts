import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    // 頁面的測試用示範版，和 package.json 建置示範版的 --base 相同
    env: { BASE_URL: '/twcb/demo' },
    // 測試在 Node 執行，沒有 Workers 的模組
    alias: { 'cloudflare:workers': fileURLToPath(new URL('./tests/cloudflare-workers.ts', import.meta.url)) },
  },
});
