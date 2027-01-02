// 每一頁共用的部分：向 /api 讀資料、顯示讀取中與錯誤、依網址參數切換畫面
import { createContext, render, useContext, useEffect, useState, type FC } from 'hono/jsx/dom';
import { staleDays, taipeiToday } from '../lib/deadlines';
import { to } from '../lib/paths';
import type { BondDetail, Market } from '../api';
import type { Meta } from '../lib/types';

const TIMEOUT_MS = 20_000;

// 2024 年以前的瀏覽器沒有 Map.groupBy
Map.groupBy ??= <K, T>(items: Iterable<T>, keyOf: (item: T, index: number) => K) => {
  const groups = new Map<K, T[]>();
  let index = 0;
  for (const item of items) {
    const key = keyOf(item, index++);
    const group = groups.get(key);
    if (group) group.push(item);
    else groups.set(key, [item]);
  }
  return groups;
};

class NotFound extends Error {}
/** 還沒接上資料庫 */
class NoData extends Error {}

/** API 回應的格式，也是每一頁拿到的資料 */
export interface Page<T> {
  meta: Meta;
  data: T;
}

/** 讀不到時一律丟出錯誤，由 start() 顯示訊息，不用其他數字代替 */
async function request<T>(path: string): Promise<T> {
  const response = await fetch(to(`/api${path}`), { signal: AbortSignal.timeout(TIMEOUT_MS) });
  if (response.status === 404 && path.startsWith('/bonds/')) throw new NotFound(path);
  if (response.status === 503 && (await response.json()).error === 'no_database') throw new NoData(path);
  if (!response.ok) throw new Error(`${path} 回應 ${response.status}`);
  return (await response.json()) as T;
}

export const getJson = <T,>(path: string) => request<Page<T>>(path);

export const loadMeta = async () => ({ meta: await request<Meta>('/meta') });
export const loadMarket = () => getJson<Market>('/market');

/** 目前網址裡的債券代號，/twcb/cb/:code/... */
const bondCode = () => location.pathname.slice(to('/cb/').length).split('/')[0]!;
/** 個別債券的資料；part 是 /bonds/:code 底下的其他資料 */
export const loadBond = () => getJson<BondDetail>(`/bonds/${bondCode()}`);
export const loadBondPart = async <T,>(part: string) => (await getJson<T>(`/bonds/${bondCode()}/${part}`)).data;

const MetaContext = createContext<Meta | null>(null);
export const useMeta = () => useContext(MetaContext)!;

/**
 * 讀資料，再畫到各個區塊。views 的 key 是選擇器。
 * 讀不到時顯示原因與重試按鈕，不會出現示範資料。
 */
export function start<T extends { meta: Meta }>(load: () => Promise<T>, views: Record<string, FC<T>>) {
  const roots = Object.entries(views).map(([selector, View]) => ({ root: document.querySelector<HTMLElement>(selector)!, View }));
  const run = async () => {
    try {
      const data = await load();
      for (const { root, View } of roots) {
        render(
          <MetaContext.Provider value={data.meta}>
            <View {...data} />
          </MetaContext.Provider>,
          root,
        );
      }
      showMeta(data.meta);
      // 內容剛畫好，瀏覽器還沒捲到網址指定的段落
      if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
    } catch (error) {
      if (error instanceof NoData) {
        noIndex();
        for (const { root } of roots) render(<Waiting />, root);
        return;
      }
      console.error(error);
      const missing = error instanceof NotFound;
      if (missing) noIndex();
      const retry = () => {
        for (const { root } of roots) render(<p class="loading" role="status">正在讀取資料</p>, root);
        void run();
      };
      for (const { root } of roots) render(missing ? <Missing /> : <Failed retry={retry} />, root);
    }
  };
  void run();
}

const Failed = ({ retry }: { retry: () => void }) => (
  <div class="panel failed" role="alert">
    <h2>資料暫時讀不到</h2>
    <p>網站開得起來，但是讀資料時出錯或等太久。這裡不會用其他數字代替。</p>
    <button type="button" onClick={retry}>再試一次</button>
  </div>
);

const Waiting = () => (
  <p class="panel failed">還沒有真實資料，接上資料庫後才會顯示。<a href={to('/demo/')}>先看示範版</a></p>
);

const Missing = () => (
  <div class="panel failed">
    <h1>找不到這檔債券</h1>
    <p>代號可能打錯了，或這檔債券不在資料裡。這裡不收私募債和交換公司債。</p>
    <p><a href={to('/')}>重新查詢</a>，或<a href={to('/bonds')}>看全部可轉債</a></p>
  </div>
);

function noIndex() {
  const robots = document.createElement('meta');
  robots.name = 'robots';
  robots.content = 'noindex';
  document.head.append(robots);
}

/** 每一頁上方的示範或過期說明，與頁尾的資料日期 */
function showMeta(meta: Meta) {
  if (meta.isDemo) noIndex();
  // 示範資料的日期是固定的，不算過期
  const late = meta.isDemo ? null : staleDays(meta.dataDate, taipeiToday());
  render(
    <>
      {meta.isDemo && (
        <p class="demo-bar" role="note">
          <span class="wrap">示範資料：公司、價格和研究結果全部是虛構的</span>
        </p>
      )}
      {late !== null && (
        <p class="late" role="note">
          <span class="wrap">
            <strong>資料停在 {meta.dataDate}</strong>，已經 {late} 天沒有更新，可能是連假，也可能是更新失敗。期限請以公司公告為準。
          </span>
        </p>
      )}
    </>,
    document.querySelector<HTMLElement>('#notice')!,
  );
  document.querySelector('#data-date')!.textContent = `資料日期 ${meta.dataDate}。來源：${meta.sources.map((source) => source.name).join('、')}。`;
}

/** 分頁標題。靜態頁面建置時還不知道是哪一檔債券 */
export function useTitle(title: string) {
  useEffect(() => {
    document.title = `${title}｜臺灣可轉債定價研究`;
  }, [title]);
}

/** 網址的參數。點同一頁的「?...」連結時只更新畫面，不重新載入 */
export function useSearch(): URLSearchParams {
  const [search, setSearch] = useState(location.search);
  useEffect(() => {
    const sync = () => setSearch(location.search);
    const click = (event: MouseEvent) => {
      const link = (event.target as Element).closest('a');
      if (!link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      if (link.origin !== location.origin || link.pathname !== location.pathname || link.search === location.search) return;
      event.preventDefault();
      go(link.href);
    };
    addEventListener('popstate', sync);
    document.addEventListener('click', click);
    return () => {
      removeEventListener('popstate', sync);
      document.removeEventListener('click', click);
    };
  }, []);
  return new URLSearchParams(search);
}

/** 換成同一頁的另一個網址，並通知 useSearch */
export function go(href: string) {
  history.pushState(null, '', href);
  dispatchEvent(new PopStateEvent('popstate'));
}

/** 組合 class：字串直接用，物件取值為真的 key */
export const cx = (names: (string | false | null | undefined | Record<string, unknown>)[]) =>
  names
    .flatMap((name) => (name && typeof name === 'object' ? Object.keys(name).filter((key) => name[key]) : name || []))
    .join(' ') || undefined;
