"""股票漲跌時，可轉債跟隨的程度是否不對稱、和模型相比如何，以及兩者的報酬與風險。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from .regression import Fit, fit


TRADING_DAYS = 244
# 轉換價值在這個範圍以下是價外，以上是價內，和網站相同
OUT_OF_THE_MONEY, IN_THE_MONEY = 90.0, 110.0
EXTRA = ("stock_price", "conversion_price", "theoretical_price", "delta", "deviation")


def paired_returns(panel: pd.DataFrame, *, weekly: bool = False) -> pd.DataFrame:
    """可轉債與股票在同一段期間的報酬，只用兩者都有成交的相鄰兩個交易日（或相鄰兩週的最後一次成交）。

    有理論價與 Delta 時，另外算出模型在同一段期間的報酬，以及期初的轉換價值、偏誤與彈性。
    """
    prices = ["close", "stock_adjusted_close"]
    data = panel[["bond_code", "trade_date", *prices, *(name for name in EXTRA if name in panel)]].copy()
    if weekly:
        data = data.dropna(subset=prices)
        data["period"] = pd.to_datetime(data["trade_date"]).dt.to_period("W").map(lambda p: p.ordinal)
        data = data.sort_values("trade_date").groupby(["bond_code", "period"], as_index=False).last()
    else:
        data["period"] = np.unique(data["trade_date"], return_inverse=True)[1]
        data = data.dropna(subset=prices)
    data = data.sort_values(["bond_code", "period"], ignore_index=True)
    by = data.groupby("bond_code")
    data["bond_return"] = by["close"].pct_change()
    data["stock_return"] = by["stock_adjusted_close"].pct_change()
    if set(EXTRA) <= set(data):
        value = 100 * data["stock_price"] / data["conversion_price"]
        data["model_return"] = by["theoretical_price"].pct_change(fill_method=None)
        data["start_value"] = value.groupby(data["bond_code"]).shift()
        data["start_deviation"] = by["deviation"].shift()
        # 股票漲 1% 時，模型認為可轉債市價該漲幾 %
        data["elasticity"] = by["delta"].shift() * data["start_value"] / by["close"].shift()
    data = data[by["period"].diff() == 1].copy()
    data["up"], data["down"] = data["stock_return"].clip(lower=0), data["stock_return"].clip(upper=0)
    return data


def asymmetry(returns: pd.DataFrame) -> tuple[Fit, pd.Series]:
    """回傳（上漲與下跌的參與程度, 兩者差異的檢定）。差異大於 0 表示跟漲多於跟跌。"""
    both = fit(returns, "bond_return", ["up", "down"])
    data = returns.assign(difference=returns["up"], total=returns["stock_return"])
    # r = b⁻ × 股票報酬 +（b⁺ − b⁻）× 上漲部分
    return both, fit(data, "bond_return", ["total", "difference"]).table().loc["difference"]


def groups(returns: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """依期初的價內外程度，以及當天期初偏誤的高低分組。只看期初，避免用到當天的漲跌。"""
    value = returns["start_value"]
    middle = returns.groupby("trade_date")["start_deviation"].transform("median")
    known = returns["start_deviation"].notna()
    return {
        "價外": returns[value <= OUT_OF_THE_MONEY],
        "價平": returns[(value > OUT_OF_THE_MONEY) & (value < IN_THE_MONEY)],
        "價內": returns[value >= IN_THE_MONEY],
        "偏誤較低": returns[known & (returns["start_deviation"] <= middle)],
        "偏誤較高": returns[known & (returns["start_deviation"] > middle)],
    }


def against_model(returns: pd.DataFrame) -> dict[str, Fit]:
    """實際的參與程度和模型比較。漲多跌少本來就是選擇權的特性，所以要看和模型的差距。

    「實際減模型」的係數為 0，或「Delta 的倍數」為 1，表示和模型相同。
    """
    used = returns.dropna(subset=["model_return", "elasticity"])
    used = used.assign(
        gap=used["bond_return"] - used["model_return"],
        delta_up=used["elasticity"] * used["up"],
        delta_down=used["elasticity"] * used["down"],
    )
    return {
        "模型隱含": fit(used, "model_return", ["up", "down"]),
        "實際減模型": fit(used, "gap", ["up", "down"]),
        "Delta 的倍數": fit(used, "bond_return", ["delta_up", "delta_down"]),
    }


def risk(prices: pd.Series, returns: pd.Series) -> dict[str, float]:
    """prices 是期間內每次觀察的價格；returns 是相鄰交易日的報酬。"""
    path = prices.to_numpy(float)
    return {
        "累積報酬": path[-1] / path[0] - 1,
        "年化波動度": float(returns.std() * np.sqrt(TRADING_DAYS)),
        "最大回落": float((1 - path / np.maximum.accumulate(path)).max()),
        "下檔標準差": float(np.sqrt((returns.clip(upper=0) ** 2).mean() * TRADING_DAYS)),
    }


def risk_comparison(panel: pd.DataFrame, *, minimum: int = 60) -> pd.DataFrame:
    """每檔可轉債與標的股票在相同日子的報酬與風險，再對債券取平均。至少要有 minimum 段相鄰交易日的報酬。

    股票用還原股價，已計入股利；可轉債的票面利率都是 0。各檔的期間重疊，信賴區間會偏窄，只適合描述。
    """
    paired = paired_returns(panel[["bond_code", "trade_date", "close", "stock_adjusted_close"]])
    common = panel.dropna(subset=["close", "stock_adjusted_close"]).sort_values("trade_date")
    by_code, rows = dict(list(common.groupby("bond_code"))), []
    for code, returns in paired.groupby("bond_code"):
        if len(returns) < minimum:
            continue
        path = by_code[code]
        bond = risk(path["close"], returns["bond_return"])
        stock = risk(path["stock_adjusted_close"], returns["stock_return"])
        rows += [{"measure": name, "bond": bond[name], "stock": stock[name], "difference": bond[name] - stock[name]} for name in bond]
    if len(rows) < 8:
        raise ValueError(f"成交日至少 {minimum} 天的債券不到兩檔")
    result = {}
    for name, part in pd.DataFrame(rows).groupby("measure", sort=False):
        for column, label in (("bond", "可轉債"), ("stock", "股票"), ("difference", "可轉債減股票")):
            values = part[column]
            error = values.std() / np.sqrt(len(values))
            width = stats.t.ppf(0.975, len(values) - 1) * error
            result[f"{name}：{label}"] = [values.mean(), error, values.mean() - width, values.mean() + width, len(values)]
    return pd.DataFrame(result, index=["coefficient", "standard_error", "low", "high", "bonds"]).T
