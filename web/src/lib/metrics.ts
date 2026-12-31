export function conversionValue(stockPrice: number, conversionPrice: number): number {
  return (100 / conversionPrice) * stockPrice;
}

export function conversionPremium(bondPrice: number | null, value: number): number | null {
  return bondPrice === null ? null : bondPrice / value - 1;
}

/** 正值代表市價高於理論價 */
export function priceDeviation(marketPrice: number | null, theoreticalPrice: number | null): number | null {
  if (marketPrice === null || theoreticalPrice === null) return null;
  return (marketPrice - theoreticalPrice) / theoreticalPrice;
}

/** 餘額相對發行總額減少的比例，包含轉換、賣回與買回 */
export function reducedRatio(issueAmount: number, outstandingAmount: number): number {
  return 1 - outstandingAmount / issueAmount;
}
