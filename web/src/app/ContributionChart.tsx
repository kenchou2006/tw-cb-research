import { formatPoints } from '../lib/format';
import type { Explanation } from '../lib/types';
import { cx } from './page';

interface Props {
  explanation: Explanation;
}

export function ContributionChart({ explanation: { contributions } }: Props) {
  const max = Math.max(...contributions.map((item) => Math.abs(item.shapValue)), 1e-9);

  // 每個數值都直接標在旁邊，所以不需要另外的提示框或表格
  return (
    <ul class="items">
      {
        contributions.map((item) => {
          const width = `${(Math.abs(item.shapValue) / max) * 50}%`;
          const positive = item.shapValue >= 0;
          return (
            <li>
              <span>{item.feature}</span>
              <span class="track" aria-hidden="true">
                <span class={cx(['bar', positive ? 'positive' : 'negative'])} style={{ width }} />
              </span>
              <span class="num">{formatPoints(item.shapValue).replace('個百分點', '點')}</span>
            </li>
          );
        })
      }
    </ul>
  );
}
