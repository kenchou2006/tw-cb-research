import { MODEL_LABELS } from '../lib/format';
import type { Meta } from '../lib/types';

export const Models = ({ meta }: { meta: Meta }) => (
  <>
    {meta.isDemo && <p><strong>兩個都還沒有正式結果，網站上的理論價和原因是虛構的。</strong></p>}
    {!meta.isDemo && meta.models.length === 0 && <p><strong>兩個都還沒有發布結果，所以網站上沒有理論價和偏誤。</strong></p>}
    <dl>{meta.models.map((model) => <div><dt>{MODEL_LABELS[model.kind]}</dt><dd>{model.version}</dd></div>)}</dl>
  </>
);

export const Sources = ({ meta }: { meta: Meta }) => (
  <>
    <dl>
      {meta.sources.map((source) => <div><dt>{source.url ? <a href={source.url}>{source.name}</a> : source.name}</dt><dd>{source.attribution.replace(/。?$/, '。')}{source.dataDate && `資料到 ${source.dataDate}。`}</dd></div>)}
    </dl>
    {!meta.isDemo && <p>只收公開發行的可轉債，不收私募債和交換公司債。</p>}
  </>
);
