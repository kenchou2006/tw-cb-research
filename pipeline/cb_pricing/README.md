# 可轉債理論價計算

輸入契約條款與市場參數，算出理論價、債券與股權部分，以及 Delta。目前只用虛構合約與文獻範例檢驗，**還沒有用過真實行情**。

```python
from cb_pricing import Bond, Call, Market, Put, price_bond

bond = Bond(
    maturity=2.6,                    # 剩餘年限；時間都以「距評價日幾年」表示
    conversion_price=50.0,
    puts=(Put(time=1.1, price=101.0),),
    call=Call(start=0.0, end=2.49, price=100.0, trigger_ratio=1.3, consecutive_days=30),
)
market = Market(stock_price=48.0, volatility=0.35, risk_free_rate=0.015, credit_spread=0.02)
price_bond(bond, market)             # Valuation(price, debt, equity, delta)
```

`delta` 是對轉換價值的敏感度，與資料表 `core.valuation.delta` 的定義相同。

## 執行檢驗

在 `pipeline/` 資料夾：

```sh
pip install -r requirements-pricing-dev.txt
python -m pytest tests/test_cb_pricing.py
python -m benchmarks.standards              # 列出每項誤差與門檻
python -m benchmarks.standards --holdout    # 保留題
```

參考值在 `benchmarks/references.json`。要重算才需要安裝 QuantLib 與 SciPy，再執行 `python benchmarks/make_references.py`。

## 方法

- 信用風險採 Tsiveriotis–Fernandes（1998，以下稱 TF）：債券部分以無風險利率加信用利差折現，股權部分以無風險利率折現。
- 以三元樹求解。和二元樹是同一個模型，但節點可以對齊贖回門檻與契約日期。
- 「連續 30 個交易日收盤價達轉換價 1.3 倍」會逐日追蹤已達標幾天，不用單一門檻近似。

改進過程見 [IMPROVEMENT_LOG.md](IMPROVEMENT_LOG.md)。

## 目前的假設與限制

- 假設發行人一符合條件就贖回，且沒有計入約 30 天的通知期。實務上發行人可能不贖回。
- 沒有計入轉換後的股本稀釋，也沒有計入停止轉換期間。
- 沒有模擬轉換價向下重設。除權息造成的轉換價調整，等同假設投資人不受股利影響，所以 `dividend_yield` 預設為 0。
- 付息日先付息，再決定是否贖回、賣回或轉換；到期時轉換則領不到最後一期票息。
- 一年以 244 個交易日計算。
- TF 模型在有信用利差時有一個已知的內部矛盾：可贖回的債券偶爾會比不可贖回的略貴（虛構案例中約 0.06 元）。獨立的有限差分法也得到相同結果，所以不是程式錯誤。
