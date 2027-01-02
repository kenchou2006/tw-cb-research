import { defineConfig } from 'astro/config';

export default defineConfig({
  // 示範版是同一份頁面，用 --base /twcb/demo 再建置一次，站內連結和資料的網址都跟著換（見 package.json）
  base: '/twcb',
  output: 'static',
  trailingSlash: 'never',
  // 產生 bonds.html 而不是 bonds/index.html，網址結尾就沒有斜線
  build: { format: 'file' },
  vite: {
    // 只影響 npm run dev：資料由另外執行的 wrangler dev 提供，所有債券共用同一份頁面（正式環境由 src/worker.ts 處理）
    server: { proxy: { '^/twcb/(demo/)?api/': 'http://localhost:8787' } },
    plugins: [
      {
        name: 'bond-pages',
        configureServer(server) {
          server.middlewares.use((request, _response, next) => {
            request.url = request.url.replace(/^(\/twcb(\/demo)?\/cb)\/[^/?]+/, '$1/_');
            next();
          });
        },
      },
    ],
  },
});
