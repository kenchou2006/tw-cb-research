/** ring 要自己處理；dot 公司會付錢；square 公司提前收回；small 知道就好 */
export type Shape = 'ring' | 'dot' | 'square' | 'small';

export const Mark = ({ shape }: { shape: Shape }) => <i class={`mark-${shape}`} aria-hidden="true"></i>;
