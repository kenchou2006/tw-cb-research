import { useMeta } from './page';

// 只放在研究結論旁邊，一個結論一次，避免單獨截圖或引用時被當成真的結果。
// 其他地方靠每頁固定在上方的說明與圖上的浮水印
export const DemoTag = () => (useMeta().isDemo ? <small class="sample">（虛構數字）</small> : null);
