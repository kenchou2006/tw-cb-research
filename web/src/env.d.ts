/// <reference types="astro/client" />

// HYPERDRIVE 只在設定了資料庫時存在（見 wrangler.jsonc）
declare module 'cloudflare:workers' {
  export const env: { HYPERDRIVE?: { connectionString: string } };
}
