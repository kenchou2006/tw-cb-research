import { defineConfig } from 'astro/config';

const base = '/twcb';

export default defineConfig({
  base,
  output: 'static',
  trailingSlash: 'never',
  // 產生 bonds.html 而不是 bonds/index.html，網址結尾就沒有斜線
  build: { format: 'file' },
  vite: {
    // 只影響 npm run dev：資料由另外執行的 wrangler dev 提供，所有債券共用同一份頁面（正式環境由 src/worker.ts 處理）
    server: { proxy: { [`${base}/api`]: 'http://localhost:8787' } },
    plugins: [
      {
        name: 'bond-pages',
        configureServer(server) {
          server.middlewares.use((request, _response, next) => {
            request.url = request.url.replace(/^\/twcb\/cb\/[^/?]+/, `${base}/cb/_`);
            next();
          });
        },
      },
    ],
  },
});
