import type { Bond } from '../lib/types';
import { useMeta } from './page';
import { to } from '../lib/paths';

interface Props {
  bond: Bond;
  current: 'bond' | 'research' | 'scenario' | 'compare';
}

/** 一檔債券的研究頁。還沒有市價時，試算和比較都是空的，不放連結 */
export const researchPages = (code: string, hasBondQuotes: boolean) =>
  [
    { key: 'research', href: to(`/cb/${code}/research`), label: '市價和理論價', about: '差多少、為什麼、過去的走勢，以及這些數字可不可靠' },
    { key: 'scenario', href: to(`/cb/${code}/scenario`), label: '改變假設', about: '股價、波動度或信用利差改變時，理論價變成多少' },
    { key: 'compare', href: to(`/cb/${code}/compare`), label: '和股票比', about: '同一段期間的漲跌、起伏，以及跟漲跟跌的程度' },
  ].filter(({ key }) => hasBondQuotes || key === 'research');

export function BondHeader({ bond, current }: Props) {
  const { hasBondQuotes } = useMeta();
  return (
    <header class="bond-head">
      <h1>{bond.name}</h1>
      <p>代號 {bond.code}，可以換成{bond.stockName}（{bond.stockId}）的股票{bond.delistedDate && `。已在 ${bond.delistedDate} 下櫃`}</p>
      <nav aria-label="這檔債券的頁面">
        <ul class="tabs">
          <li><a href={to(`/cb/${bond.code}`)} aria-current={current === 'bond' ? 'page' : undefined}>債券資料</a></li>
          <li class="label">研究</li>
          {researchPages(bond.code, hasBondQuotes).map(({ key, href, label }) => <li><a href={href} aria-current={current === key ? 'page' : undefined}>{label}</a></li>)}
        </ul>
      </nav>
    </header>
  );
}
