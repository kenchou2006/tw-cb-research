import type { Bond } from '../lib/types';
import { useMeta } from './page';
import { to } from '../lib/paths';

interface Props {
  bond: Bond;
  current: 'bond' | 'research' | 'scenario' | 'compare';
}

export function BondHeader({ bond, current }: Props) {
  const base = to(`/cb/${bond.code}`);
  const { hasBondQuotes } = useMeta();
  // 還沒有市價時，試算和比較都是空的，先不放連結
  const research = [
    { key: 'research', href: `${base}/research`, label: '市價和理論價' },
    { key: 'scenario', href: `${base}/scenario`, label: '改變假設' },
    { key: 'compare', href: `${base}/compare`, label: '和股票比' },
  ].filter(({ key }) => hasBondQuotes || key === 'research' || key === current);

  return (
    <header class="bond-head">
      <h1>{bond.name}</h1>
      <p>代號 {bond.code}，可以換成{bond.stockName}（{bond.stockId}）的股票{bond.delistedDate && `。已在 ${bond.delistedDate} 下櫃`}</p>
      <nav aria-label="這檔債券的頁面">
        <ul>
          <li><a href={base} aria-current={current === 'bond' ? 'page' : undefined}>拿回本金</a></li>
          <li class="group">研究</li>
          {research.map(({ key, href, label }) => <li><a href={href} aria-current={current === key ? 'page' : undefined}>{label}</a></li>)}
        </ul>
      </nav>
    </header>
  );
}
