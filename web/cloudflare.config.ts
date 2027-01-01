import { bindings, defineConfig } from 'cf/config';

// 兩個都沒設定時，網站使用虛構的示範資料。
// 本機連線字串由 Cloudflare 的工具直接讀取，不會寫進建置結果。
const hyperdriveId = process.env.HYPERDRIVE_ID;
const hasLocalDatabase = Boolean(process.env.CLOUDFLARE_HYPERDRIVE_LOCAL_CONNECTION_STRING_HYPERDRIVE);

export default defineConfig({
  worker: {
    name: 'tw-cb-research',
    compatibilityDate: '2026-12-17',
    env: hyperdriveId || hasLocalDatabase ? { HYPERDRIVE: bindings.hyperdrive({ id: hyperdriveId ?? 'local-only' }) } : {},
  },
});
