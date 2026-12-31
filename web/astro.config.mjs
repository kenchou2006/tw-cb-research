import cloudflare from '@astrojs/cloudflare';
import { defineConfig } from 'astro/config';

export default defineConfig({
  output: 'server',
  // 沒有使用 session 與圖片轉換，關掉以免部署時自動建立 KV 與 Images binding
  session: false,
  adapter: cloudflare({ imageService: 'passthrough' }),
});
