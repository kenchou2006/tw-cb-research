import { cx } from './page';

interface Props {
  /** ring 賣回日；dot 到期日；square 公司提前贖回；small 其他日子 */
  shape: 'ring' | 'dot' | 'square' | 'small';
  /** 要自己處理而且快到了，圈裡填黃 */
  due?: boolean;
}

export const Mark = ({ shape, due = false }: Props) => <i class={cx([`mark-${shape}`, { on: due }])} aria-hidden="true"></i>;
