/** 代替 Workers 的 env；測試可以放入 HYPERDRIVE 來改讀資料庫 */
export const env: { HYPERDRIVE?: { connectionString: string } } = {};
