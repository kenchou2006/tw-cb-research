import { cx } from './page';

interface Props {
  /** ring 要自己處理；dot 公司會付錢；square 公司提前收回；small 知道就好 */
  shape: 'ring' | 'dot' | 'square' | 'small';
  /** 快到期限，圈裡填黃 */
  due?: boolean;
}

export const Mark = ({ shape, due = false }: Props) => <i class={cx([`mark-${shape}`, { on: due }])} aria-hidden="true"></i>;
