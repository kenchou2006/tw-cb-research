import { formatNumber, formatPercent, formatPoints } from './format';
import { issueParity } from './metrics';
import type { BondSummary, Explanation } from './types';

export interface Narrative {
  /** 目前只有固定句型。計畫中的 AI 說明是選配，尚未實作。 */
  generatedBy: 'template';
  sentences: string[];
}

/** 把算好的數字寫成句子，不做任何新的計算或預測 */
export function describeBond(summary: BondSummary, explanation: Explanation | null): Narrative {
  const { bond, latest, lastTrade } = summary;
  const sentences: string[] = [];

  if (latest.volume === null) {
    sentences.push(`目前沒有${bond.name}的市價資料，因此無法計算溢價率與定價偏誤。`);
    const parity = issueParity(summary);
    if (latest.stockClose !== null && parity !== null) {
      sentences.push(
        `標的股票${bond.stockName}在 ${latest.date} 的收盤價是 ${formatNumber(latest.stockClose)} 元，` +
          `是發行時轉換價 ${formatNumber(bond.issueConversionPrice)} 元的 ${formatPercent(parity, { digits: 0 })}。`,
      );
    }
    if (latest.conversionPrice === null) {
      sentences.push('轉換價在發行後可能因除權息等原因調整，目前沒有調整紀錄，所以不計算轉換價值。');
    }
  } else if (latest.close === null) {
    sentences.push(
      `${bond.name}在 ${latest.date} 沒有成交，因此不計算當日的溢價率與偏誤。` +
        (lastTrade ? `最近一次成交是 ${lastTrade.date} 的 ${formatNumber(lastTrade.close)} 元。` : ''),
    );
  } else {
    sentences.push(
      `${bond.name}在 ${latest.date} 的市價是 ${formatNumber(latest.close)} 元，` +
        (latest.conversionValue === null
          ? '目前沒有轉換價調整紀錄，所以不計算轉換價值。'
          : `立即換成股票的價值是 ${formatNumber(latest.conversionValue)} 元。`),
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
        `貢獻 ${formatPoints(main.shapValue)}。`,
    );
  }
  return { generatedBy: 'template', sentences };
}
