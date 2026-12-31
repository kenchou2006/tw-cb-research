import { formatNumber, formatPercent } from './format';
import type { BondSummary, Explanation } from './types';

export interface Narrative {
  /** 目前只有固定句型。計畫中的 AI 說明是選配，尚未實作。 */
  generatedBy: 'template';
  sentences: string[];
}

/** 把算好的數字寫成句子，不做任何新的計算或預測 */
export function describeBond({ bond, latest, lastTrade }: BondSummary, explanation: Explanation | null): Narrative {
  const sentences: string[] = [];

  if (latest.close === null) {
    sentences.push(
      `${bond.name}在 ${latest.date} 沒有成交，因此不計算當日的溢價率與偏誤。` +
        (lastTrade ? `最近一次成交是 ${lastTrade.date} 的 ${formatNumber(lastTrade.close)} 元。` : ''),
    );
  } else {
    sentences.push(
      `${bond.name}在 ${latest.date} 的市價是 ${formatNumber(latest.close)} 元，` +
        `立即換成股票的價值是 ${formatNumber(latest.conversionValue)} 元。`,
    );
    if (latest.theoreticalPrice !== null && latest.deviation !== null) {
      const direction = latest.deviation < 0 ? '低' : '高';
      sentences.push(
        `模型理論價是 ${formatNumber(latest.theoreticalPrice)} 元，市價比它${direction} ${formatPercent(Math.abs(latest.deviation))}。`,
      );
    }
  }

  const main = explanation?.contributions[0];
  if (explanation && main) {
    sentences.push(
      `在 ${explanation.date} 的偏誤模型中，影響最大的因素是「${main.feature}」，` +
        `貢獻 ${formatPercent(main.shapValue, { digits: 2, signed: true })}。`,
    );
  }
  return { generatedBy: 'template', sentences };
}
