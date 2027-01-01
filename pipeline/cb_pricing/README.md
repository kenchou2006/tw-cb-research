# 可轉債理論價計算

輸入契約條款與市場參數，算出理論價、債券與股權部分，以及 Delta。目前只用虛構合約與文獻範例檢驗，**還沒有用過真實行情**。

```python
from cb_pricing import Bond, Call, Market, Put, price_bond

bond = Bond(
    maturity=2.6,  # 剩餘年限；時間都以「距評價日幾年」表示
    conversion_price=50.0,
    puts=(Put(time=1.1, price=101.0),),
    call=Call(start=0.0, end=2.49, price=100.0, trigger_ratio=1.3, consecutive_days=30),
)
market = Market(stock_price=48.0, volatility=0.35, risk_free_rate=0.015, credit_spread=0.02)
price_bond(bond, market)  # Valuation(price, debt, equity, delta)
```

`delta` 是對轉換價值的敏感度，與資料表 `core.valuation.delta` 的定義相同。

由條款日期與股價歷史直接算某一天的理論價與偏誤：

```python
from datetime import date
from cb_pricing.daily import CallTerm, StockDay, Terms, deviation, scenarios, value_day

terms = Terms(
    maturity=date(2027, 11, 15),
    conversion_prices=((date(2024, 11, 15), 50.0), (date(2025, 8, 1), 48.0)),   # （生效日, 轉換價）
    conversion_start=date(2025, 2, 16),
    puts=((date(2026, 11, 15), 101.0),),
    call=CallTerm(date(2025, 2, 16), date(2027, 10, 6), trigger_ratio=1.3, trigger_days=30),
)
# history：每個交易日一筆 StockDay(日期, 未還原收盤價或 None, 還原係數)，至少 121 個交易日
value = value_day(terms, history, date(2026, 3, 2), risk_free_rate=0.015, credit_spread=0.02)
deviation(market_price, value.theoretical_price)      # 無成交時市價傳 None，結果也是 None
scenarios(value, (-0.1, 0, 0.1), (-0.05, 0, 0.05), (-0.01, 0, 0.01))
```

`value_day` 只使用評價日以前的資料，欄位對應資料表 `core.valuation`；`scenarios` 對應 `core.valuation_scenario`，由 `value_bonds.py` 寫入資料庫。

傳入 `model=DefaultModel(recovery=0.4, stock_drop=0.3)`，就改用 Ayache–Forsyth–Vetzal（2003）違約模型作對照。整批計算用 `value_bonds.py --model ayache`，見[資料處理說明](../README.md#比較兩個理論價公式)。

## 執行檢驗

在 `pipeline/` 資料夾：

```sh
pip install -r requirements-pricing-dev.txt
python -m pytest tests/test_cb_pricing.py tests/test_cb_inputs.py
python -m benchmarks.standards              # 列出每項誤差與門檻
python -m benchmarks.standards --holdout    # 保留題
python -m benchmarks.input_standards        # 波動度、信用利差、違約模型與每日流程，同樣可加 --holdout
```

參考值在 `benchmarks/references.json`。要重算才需要安裝 QuantLib 與 SciPy，再執行 `python benchmarks/make_references.py`。

## 方法

- 信用風險採 Tsiveriotis–Fernandes（1998，以下稱 TF）：債券部分以無風險利率加信用利差折現，股權部分以無風險利率折現。
- 以三元樹求解。和二元樹是同一個模型，但節點可以對齊贖回門檻與契約日期。
- 「連續 30 個交易日收盤價達轉換價 1.3 倍」會逐日追蹤已達標幾天，不用單一門檻近似。

- 波動度取過去 120 個交易日的還原收盤價。無成交與漲跌停的日子併入下一段報酬計算。
- 信用利差由使用者提供。`estimates.merton` 可由市值、股價波動度與負債反推，但數值通常偏低，不宜直接採用。

改進過程見 [IMPROVEMENT_LOG.md](IMPROVEMENT_LOG.md)。

## 目前的假設與限制

- 假設發行人一符合條件就贖回，且沒有計入約 30 天的通知期。實務上發行人可能不贖回。
- 沒有計入轉換後的股本稀釋，也沒有計入停止轉換期間。
- 沒有模擬轉換價向下重設。除權息造成的轉換價調整，等同假設投資人不受股利影響，所以 `dividend_yield` 預設為 0。
- 付息日先付息，再決定是否贖回、賣回或轉換；到期時轉換則領不到最後一期票息。
- 只支援「連續 N 日達門檻」的贖回條款，沒有納入流通餘額低於一成的贖回條款。`value_day` 只支援零票息債券。
- 已連續 30 日達標的債券，理論價直接等於轉換價值。實際上發行人可能沒有贖回，這些日子應另外標示。
- 沒有收盤價的日子，視為中斷連續達標；實際契約如何認定要再確認。
- 一年以 244 個交易日計算。
- TF 模型在有信用利差時有一個已知的內部矛盾：可贖回的債券偶爾會比不可贖回的略貴（虛構案例中約 0.06 元）。獨立的有限差分法也得到相同結果，所以不是程式錯誤。
