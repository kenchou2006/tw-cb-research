"""賣回日前後的偏誤，和期間內沒有賣回日的相似債券比較。"""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from .regression import mean

WINDOW = 60
# 每段 20 個交易日；第一段是比較的基準
BINS = ((-60, -41), (-40, -21), (-20, -1), (0, 20), (21, 40), (41, 60))
CONTROLS = 5
# 對照組與賣回的債券，價內外程度（ln 轉換價值÷100）與剩餘年限最多差多少
MAX_MONEYNESS_GAP, MAX_YEARS_GAP = 0.2, 1.0


def days_to_put(panel: pd.DataFrame, puts: pd.DataFrame) -> pd.Series:
    """距離下一個賣回日還有幾個交易日。賣回日超出資料範圍時不知道有幾天，是空值。"""
    calendar = np.sort(panel["trade_date"].unique())
    known = puts[puts["put_date"] <= calendar[-1]]
    day = pd.Series(np.searchsorted(calendar, panel["trade_date"].to_numpy()), index=panel.index)
    result = pd.Series(np.nan, index=panel.index)
    for code, dates in known.groupby("bond_code")["put_date"]:
        rows = day[panel["bond_code"] == code]
        event = np.searchsorted(calendar, np.sort(dates.to_numpy()))
        position = np.searchsorted(event, rows.to_numpy())
        inside = position < len(event)
        result[rows.index[inside]] = event[position[inside]] - rows.to_numpy()[inside]
    return result


def windows(panel: pd.DataFrame, puts: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    """每個賣回日前後 60 個交易日，賣回的債券與對照組的偏誤差距。

    回傳（bond_code, put_date, offset, gap, size_gap；各階段剩下幾個賣回日）。
    對照組在基準期間第一個成交日選定，之後不再更換：不同公司、整段期間沒有賣回日、價內外程度與剩餘年限相近，最多 5 檔。
    size_gap 是偏誤幅度（絕對值）的差距。
    """
    calendar = np.sort(panel["trade_date"].unique())
    data = panel[["bond_code", "stock_id", "trade_date", "deviation", "moneyness", "years_to_maturity"]].dropna(subset=["deviation"])
    data = data.assign(day=np.searchsorted(calendar, data["trade_date"].to_numpy()))
    by_code = {code: part.set_index("day") for code, part in data.groupby("bond_code")}
    by_day = dict(list(data.groupby("day")))
    counts = {"events": 0, "traded_before": 0, "matched": 0, "traded_after": 0}
    rows = []
    for code, put_date in puts[["bond_code", "put_date"]].drop_duplicates().itertuples(index=False):
        if not calendar[0] < put_date <= calendar[-1]:
            continue
        event = int(np.searchsorted(calendar, put_date))
        # 資料開始得太晚，沒有基準期間
        if event + BINS[0][1] < 0:
            continue
        counts["events"] += 1
        own = by_code.get(code)
        before = [] if own is None else own.index[(own.index >= event + BINS[0][0]) & (own.index <= event + BINS[0][1])]
        if len(before) == 0:
            continue
        counts["traded_before"] += 1
        start, last = before[0], event + WINDOW
        begins = calendar[max(0, event - WINDOW)]
        # 資料還沒到期間結束時，用日曆天估計，寧可多排除
        ends = calendar[last] if last < len(calendar) else put_date + timedelta(days=95)
        busy = set(puts.loc[(puts["put_date"] >= begins) & (puts["put_date"] <= ends), "bond_code"])
        mine, others = own.loc[start], by_day[start]
        others = others[~others["bond_code"].isin(busy) & (others["stock_id"] != mine["stock_id"])]
        apart = (others["moneyness"] - mine["moneyness"]).abs() / MAX_MONEYNESS_GAP
        older = (others["years_to_maturity"] - mine["years_to_maturity"]).abs() / MAX_YEARS_GAP
        near = others.assign(distance=np.hypot(apart, older))[(apart <= 1) & (older <= 1)].nsmallest(CONTROLS, "distance")
        if near.empty:
            continue
        counts["matched"] += 1
        control = pd.concat([by_code[c][["deviation"]] for c in near["bond_code"]])
        average = control["deviation"].groupby(level=0).agg(["mean", lambda d: d.abs().mean()])
        average.columns = ["level", "size"]
        joined = own[["deviation"]].join(average, how="inner")
        joined = joined[(joined.index >= event - WINDOW) & (joined.index <= last)]
        counts["traded_after"] += bool((joined.index >= event).any())
        rows.append(pd.DataFrame({
            "bond_code": code, "put_date": put_date, "offset": joined.index - event,
            "gap": joined["deviation"] - joined["level"], "size_gap": joined["deviation"].abs() - joined["size"],
        }))  # fmt: skip
    columns = ["bond_code", "put_date", "offset", "gap", "size_gap"]
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=columns), counts


def change_around_put(rows: pd.DataFrame, column: str) -> dict[str, tuple]:
    """每段期間的差距減去基準期間的差距，對賣回日取平均；信賴區間以債券與賣回月份群聚。"""
    rows = rows.assign(bin=pd.cut(rows["offset"].astype(float), [low - 0.5 for low, _ in BINS] + [BINS[-1][1] + 0.5], labels=False))
    averages = rows.pivot_table(index=["bond_code", "put_date"], columns="bin", values=column, aggfunc="mean")
    result = {}
    for number, (low, high) in enumerate(BINS):
        if number == 0 or number not in averages or 0 not in averages:
            continue
        change = (averages[number] - averages[0]).dropna().rename("change").reset_index()
        change["month"] = [date.year * 12 + date.month for date in change["put_date"]]
        try:
            result[f"{low} 至 {high} 日"] = mean(change, "change", lags=0, date="month")
        except ValueError:
            continue
    return result
