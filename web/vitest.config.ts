import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    // 和 astro.config.mjs 的 base 相同，測試裡的連結才會有 /twcb
    env: { BASE_URL: '/twcb' },
    // 測試在 Node 執行，沒有 Workers 的模組
    alias: { 'cloudflare:workers': fileURLToPath(new URL('./tests/cloudflare-workers.ts', import.meta.url)) },
  },
});
