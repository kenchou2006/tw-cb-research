"""偏誤是否隨時間收斂。"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd

from .regression import Fit, fit

# 第 t+h 日無成交時，往後最多找幾個交易日
MAX_WAIT = 5


def add_future(panel: pd.DataFrame, horizon: int, columns: Sequence[str] = ("close", "theoretical_price")) -> pd.DataFrame:
    """加上 horizon 個交易日後的欄位（名稱加 future_）；當天無成交者取其後 5 個交易日內首次成交。

    交易日曆取自整份資料，所以已下櫃的債券會找不到，結果是空值。
    """
    calendar = np.sort(panel["trade_date"].unique())
    data = panel.copy()
    data["day"] = np.searchsorted(calendar, data["trade_date"].to_numpy())
    traded = data.loc[data["close"].notna(), ["bond_code", "day", *columns]].sort_values("day")
    wanted = data[["bond_code", "day"]].assign(row=np.arange(len(data)), day=data["day"] + horizon).sort_values("day")
    found = pd.merge_asof(wanted, traded, on="day", by="bond_code", direction="forward", tolerance=MAX_WAIT)
    found = found.sort_values("row")
    for column in columns:
        data[f"future_{column}"] = found[column].to_numpy()
    return data


def prepare(panel: pd.DataFrame, horizon: int) -> pd.DataFrame:
    data = add_future(panel, horizon)
    data["future_deviation"] = data["future_close"] / data["future_theoretical_price"] - 1
    data["change"] = data["future_deviation"] - data["deviation"]
    # ln(1 + M) 的變動剛好等於市價變動減理論價變動，可以拆開看是誰在修正
    data["log_deviation"] = np.log1p(data["deviation"])
    data["market_change"] = np.log(data["future_close"] / data["close"])
    data["model_change"] = np.log(data["future_theoretical_price"] / data["theoretical_price"])
    data["log_change"] = data["market_change"] - data["model_change"]
    data["previous_deviation"] = data.sort_values("day").groupby("bond_code")["deviation"].shift()
    return data


def estimate(data: pd.DataFrame, horizon: int, controls: Sequence[str] = (), *, regressor: str = "deviation") -> Fit:
    """change = a + b × 偏誤 + 控制變數。b < 0 表示收斂。data 來自 prepare。"""
    return fit(data, "change", [regressor, *controls], overlap=horizon, clock="day")


def without_overlap(data: pd.DataFrame, horizon: int, controls: Sequence[str] = ()) -> Fit:
    """每隔 horizon + MAX_WAIT 個交易日取一次，觀察期間完全不重疊。"""
    return fit(data[data["day"] % (horizon + MAX_WAIT) == 0], "change", ["deviation", *controls])


def interaction(data: pd.DataFrame, horizon: int, moderator: str, controls: Sequence[str] = ()) -> Fit:
    """收斂速度是否隨 moderator 不同：看 deviation_x 的係數。

    幅度大的偏誤較容易回歸，也較容易被判為穩定，所以同時控制幅度與它和偏誤的交乘項。
    """
    used = data.dropna(subset=["change", "deviation", moderator]).copy()
    used["moderator"] = used[moderator].astype(float)
    # 標準化後，deviation 是平均情況下的收斂速度，deviation_x 是 moderator 高一個標準差時的差異
    used["moderator"] = (used["moderator"] - used["moderator"].mean()) / used["moderator"].std()
    used["deviation_x"] = used["deviation"] * used["moderator"]
    used["size"] = used["deviation"].abs()
    used["deviation_size"] = used["deviation"] * used["size"]
    names = ["deviation", "deviation_x", "moderator", "size", "deviation_size", *controls]
    return fit(used, "change", names, overlap=horizon, clock="day")


def who_corrects(data: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """把收斂拆成市價修正與理論價變動。兩個係數相減等於合計。"""
    rows = {}
    for name in ("log_change", "market_change", "model_change"):
        rows[name] = fit(data, name, ["log_deviation"], overlap=horizon, clock="day").table().iloc[0]
    return pd.DataFrame(rows).T


def stable_direction(scenarios: pd.DataFrame, closes: pd.DataFrame) -> pd.DataFrame:
    """月底的偏誤方向在 9 種假設下是否一致。

    scenarios：bond_code, trade_date, theoretical_price（股價不變的情境，每檔每月底 9 列）。
    市價低於全部或高於全部理論價為 1，否則為 0；無成交或情境不足 9 種時不判定。
    """
    ranges = scenarios.groupby(["bond_code", "trade_date"])["theoretical_price"].agg(["min", "max", "count"])
    data = closes.merge(ranges.reset_index(), on=["bond_code", "trade_date"])
    data = data[data["close"].notna() & (data["count"] == 9)]
    outside = (data["close"] < data["min"]) | (data["close"] > data["max"])
    return data[["bond_code", "trade_date"]].assign(stable=outside.astype(float))
