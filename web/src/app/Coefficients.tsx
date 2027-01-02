import { formatNumber } from '../lib/format';
import type { StudyResults } from '../lib/types';

interface Props {
  rows: StudyResults['regressions'];
  title: string;
  help: string;
}

export function Coefficients({ rows, title, help }: Props) {
  const studies = [...Map.groupBy(rows, ({ study }) => study)];

  if (rows.length === 0) return null;

  return (
    <details>
      <summary>{title}</summary>
      <p>{help}</p>
      {studies.map(([study, items]) => (
        <>
          {studies.length > 1 && <h3>{study}</h3>}
          <div class="scroll" tabindex={0} role="region" aria-label={study}>
            <table>
              <thead><tr><th scope="col">變數</th><th scope="col" class="num">係數</th><th scope="col" class="num">95% 信賴區間</th><th scope="col" class="num">觀察值</th></tr></thead>
              <tbody>
                {items.map((row) => (
                  <tr><td>{row.variable}</td><td class="num">{formatNumber(row.coefficient, 4)}</td><td class="num">{formatNumber(row.low, 4)} 至 {formatNumber(row.high, 4)}</td><td class="num">{formatNumber(row.observations, 0)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ))}
    </details>
  );
}
