# 模擬剛上線的狀態：有發行資料、股價、財報，沒有可轉債市價、目前轉換價、理論價與研究結果
import sys
p = sys.argv[1] + '/src/lib/demo-repository.ts'
s = open(p, encoding='utf-8').read()
s = s.replace('export const demoRepository: Repository = {', 'const base: Repository = {')
s += '''
const day = (d: DailyMetric): DailyMetric => ({ ...d, close: null, volume: null, conversionPrice: null, conversionValue: null, premium: null, theoreticalPrice: null, delta: null, volatility: null, creditSpread: null, deviation: null });
const strip = (s: BondSummary): BondSummary => ({ bond: { ...s.bond, maturityPrice: null }, latest: day(s.latest), lastTrade: null, priceChange: null });
export const demoRepository: Repository = {
  ...base,
  async getMeta() { return { ...(await base.getMeta()), isDemo: false, hasBondQuotes: false, models: [] }; },
  async listBonds() { return (await base.listBonds()).map(strip); },
  async getBond(code) { const s = await base.getBond(code); return s && strip(s); },
  async getHistory(code) { return (await base.getHistory(code)).map(day); },
  async getConversionPrices(code) { return (await base.getConversionPrices(code)).slice(0, 1); },
  async getCallTerms() { return []; },
  async getExplanation() { return null; },
  async getScenarios() { return null; },
  async getPutWindow() { return []; },
  async getMarketDeviation() { return []; },
  async getFactorImportance() { return []; },
  async getStudyResults() { return { convergence: [], regressions: [], portfolios: [], models: [] }; },
  async listEvents(f) { return (await base.listEvents(f)).filter((e) => !['call', 'conversion_suspension', 'conversion_price_change'].includes(e.type)).map((e) => ({ ...e, note: null })); },
};
'''
open(p, 'w', encoding='utf-8').write(s)
