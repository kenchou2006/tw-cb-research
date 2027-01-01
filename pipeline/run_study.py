"""用 core 的行情與理論價，計算影響因素、收斂、分組報酬與模型比較，並寫回 core。

用法：
  DATABASE_URL=... python pipeline/run_study.py --train-end 2027-07-31 --validation-end 2027-08-31 [--volatility-days 60] [--spread-set low] [--model ayache]

每次執行都是新的版本，預設不公開。測試期只能在模型定案後使用一次，所以沒有加 --final 時不計算測試期的結果。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import date

import numpy as np
import pandas as pd
import psycopg

import formula
from cb_analysis import convergence, learning, panel, participation, portfolio, put_dates
from cb_analysis.regression import Fit, fit, identified, mean
from cb_pricing import DefaultModel

STUDY_VERSION = "study-2"
HORIZONS = (20, 60)
# 成交太少時，收盤價可能只反映一兩筆交易
MIN_TRADES = 5
# 網站與論文使用的變數名稱
LABELS = {
    "moneyness": "價內外程度",
    "volatility": "歷史波動度",
    "credit_spread": "信用利差",
    "years_to_maturity": "剩餘年限",
    "years_to_put": "距離賣回日",
    "untraded_ratio": "無成交日比例",
    "log_amount": "成交金額",
    "amihud": "不流動性",
    "debt_ratio": "負債比",
    "current_ratio": "流動比",
    "operating_margin": "營業利益率",
    "is_secured": "有擔保",
    "outstanding_ratio": "流通餘額比例",
    "put_pressure": "賣回兌現壓力",
    "put_pressure_all": "賣回兌現壓力（不論轉換價值）",
    "put_over_working_capital": "賣回金額超過營運資金",
    "amihud_moneyness": "不流動性 × 價內外程度",
    "momentum": "股票近期報酬",
    "deviation": "偏誤",
    "previous_deviation": "前一日偏誤",
    "size": "偏誤幅度",
    "deviation_size": "偏誤 × 偏誤幅度",
    "stable": "偏誤方向穩定",
}

# 每檔債券每個交易日一列。沒有可轉債行情的日子不列入：不知道有沒有成交，不能當成無成交
DAILY = """
select b.bond_code, b.stock_id, p.trade_date, p.close::float8, p.high::float8, p.low::float8, p.volume,
       p.reference_price::float8, p.average_price::float8, p.trade_count::float8, p.amount::float8,
       exists (select from core.stock_alert a where a.stock_id = b.stock_id
               and p.trade_date between a.start_date and a.end_date) as on_alert,
       v.theoretical_price::float8, v.delta::float8, v.call_condition_met, v.volatility::float8, v.credit_spread::float8,
       s.close::float8 as stock_price, (s.close * s.adjustment_factor)::float8 as stock_adjusted_close,
       c.price::float8 as conversion_price, b.maturity_date, b.is_secured,
       (select min(x.put_date) from core.put_schedule x where x.bond_code = b.bond_code and x.put_date >= p.trade_date) as next_put_date,
       (select x.outstanding_amount / b.issue_amount from core.bond_balance x
        where x.bond_code = b.bond_code and x.as_of_date <= p.trade_date
        order by x.as_of_date desc limit 1)::float8 as outstanding_ratio,
       f.debt_ratio::float8, f.current_ratio::float8, f.operating_margin::float8, f.current_assets::float8,
       f.current_liabilities::float8
from core.bond_daily_price p
join core.bond b using (bond_code)
left join core.valuation v on v.model_run_id = %(run)s and v.bond_code = b.bond_code and v.trade_date = p.trade_date
left join core.stock_daily_price s on s.stock_id = b.stock_id and s.trade_date = p.trade_date
left join lateral (
  select x.price from core.conversion_price x
  where x.bond_code = b.bond_code and x.effective_date <= p.trade_date and p.trade_date <= b.conversion_price_known_through
  order by x.effective_date desc limit 1
) c on true
left join lateral (
  select x.total_liabilities / x.total_assets as debt_ratio, x.current_assets / nullif(x.current_liabilities, 0) as current_ratio,
         x.operating_income / nullif(x.revenue, 0) as operating_margin, x.current_assets, x.current_liabilities
  from core.company_financial x
  where x.stock_id = b.stock_id and x.published_date <= p.trade_date
  order by x.fiscal_year desc, x.fiscal_quarter desc limit 1
) f on true
order by b.bond_code, p.trade_date
"""

PUTS = """
select b.stock_id, b.bond_code, s.put_date, s.put_price::float8
from core.put_schedule s join core.bond b using (bond_code)
"""


def query(conn, sql, parameters=None) -> pd.DataFrame:
    cursor = conn.execute(sql, parameters)
    return pd.DataFrame(cursor.fetchall(), columns=[column.name for column in cursor.description])


def add_put_pressure(daily: pd.DataFrame, puts: pd.DataFrame) -> pd.DataFrame:
    """同一家公司未來 12 個月可能被賣回的金額上限 ÷ 流動資產（put_pressure）。

    只計入轉換價值低於賣回價的債券，因為較高時投資人多半會轉換。缺少任何一項時是空值。
    另外加上：不論轉換價值都計入的 put_pressure_all、金額是否超過營運資金的 put_over_working_capital，
    以及這一檔自己有沒有可能被賣回的 own_put。
    """
    rows = daily[["bond_code", "stock_id", "trade_date", "outstanding_amount", "stock_price", "conversion_price"]]
    pairs = rows.merge(puts[["bond_code", "put_date", "put_price"]], on="bond_code", how="left")
    today = pd.to_datetime(pairs["trade_date"])
    due = pd.to_datetime(pairs["put_date"])
    inside = (due >= today) & (due < today + pd.DateOffset(months=12))
    value = 100 * pairs["stock_price"] / pairs["conversion_price"]
    amount = pairs["outstanding_amount"] * pairs["put_price"] / 100
    # 12 個月內沒有賣回日，或轉換比較有利時，確定是 0；其他情況缺資料就是未知
    pairs["amount"] = amount.where(value < pairs["put_price"], value.where(value.isna(), 0.0)).where(inside, 0.0)
    pairs["amount_all"] = amount.where(inside, 0.0)
    company = ["stock_id", "trade_date"]
    data = daily
    for column, name in (("amount", "put_amount"), ("amount_all", "put_amount_all")):
        unknown = pairs[column].isna().groupby([pairs[key] for key in company]).any()
        data = data.join(pairs.groupby(company)[column].sum().mask(unknown).rename(name), on=company)
    own = (inside & (value < pairs["put_price"])).groupby([pairs["bond_code"], pairs["trade_date"]]).any().rename("own_put")
    data = data.join(own, on=["bond_code", "trade_date"])
    capital = data["current_assets"] - data["current_liabilities"]
    over = (data["put_amount"] > capital.clip(lower=0)).astype(float)
    return data.assign(
        put_pressure=data["put_amount"] / data["current_assets"],
        put_pressure_all=data["put_amount_all"] / data["current_assets"],
        put_over_working_capital=over.where(data["put_amount"].notna() & capital.notna()),
    )


def find_run(conn, volatility_days: int, lag: int = 0, spread_set: str = "base", model: DefaultModel | None = None) -> int | None:
    """設定相同的最新一組理論價。公式與它的設定也要相同，兩個公式才不會混在一起。"""
    wanted = formula.parameters(model)
    settings = [json.dumps(wanted[name]) if name in wanted else None for name in ("recovery", "stock_drop")]
    row = conn.execute(
        """select model_run_id from core.model_run where kind = 'valuation' and (parameters->>'volatility_days')::int = %s
             and coalesce((parameters->>'volatility_lag')::int, 0) = %s and coalesce(parameters->>'spread_set', 'base') = %s
             and coalesce(parameters->>'model', %s) = %s
             and parameters->'recovery' is not distinct from %s::jsonb and parameters->'stock_drop' is not distinct from %s::jsonb
           order by model_run_id desc limit 1""",
        (volatility_days, lag, spread_set, formula.MAIN, wanted["model"], *settings),
    ).fetchone()
    return row and row[0]


def valuation_run(conn, volatility_days: int, spread_set: str = "base", model: DefaultModel | None = None) -> int:
    found = find_run(conn, volatility_days, spread_set=spread_set, model=model)
    if found is None:
        options = f"--volatility-days {volatility_days} --spread-set {spread_set}{formula.arguments(model)}"
        sys.exit(f"沒有用這組設定計算的理論價，請先執行 value_bonds.py {options}")
    return found


def fixed_prices(conn, volatility_days: int, horizon: int, spread_set: str = "base", model: DefaultModel | None = None) -> pd.DataFrame | None:
    """用 horizon 個交易日之前的波動度算出的理論價；還沒計算時回傳 None。"""
    found = find_run(conn, volatility_days, horizon, spread_set, model)
    if found is None:
        print(f"{horizon} 日 固定波動度：略過，請先執行 value_bonds.py --volatility-lag {horizon}{formula.arguments(model)}", flush=True)
        return None
    return query(
        conn,
        "select bond_code, trade_date, theoretical_price::float8 as fixed_price from core.valuation where model_run_id = %s",
        (found,),
    )


def load(conn, run_id: int) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """回傳（整理好變數的每日資料, 月底偏誤方向是否穩定, 月底 9 種假設的理論價, 賣回日）。"""
    daily = query(conn, DAILY, {"run": run_id})
    if daily.empty or daily["theoretical_price"].notna().sum() == 0:
        sys.exit("沒有同時具備可轉債行情與理論價的資料，還不能估計")
    amounts = query(conn, "select bond_code, issue_amount::float8 from core.bond").set_index("bond_code")["issue_amount"]
    daily["outstanding_amount"] = daily["outstanding_ratio"] * daily["bond_code"].map(amounts)
    # 整欄都是空值時會變成文字型態，不能計算
    numbers = ["close", "delta", "reference_price", "average_price", "trade_count", "amount", "current_assets", "current_liabilities"]
    daily[numbers] = daily[numbers].astype(float)
    puts = query(conn, PUTS)
    data = panel.build(add_put_pressure(daily, puts))
    data["amihud_moneyness"] = data["amihud"] * data["moneyness"]
    scenarios = query(
        conn,
        """select bond_code, trade_date, volatility_change::float8, credit_spread_change::float8, theoretical_price::float8 from core.valuation_scenario
           where model_run_id = %s and stock_change = 0""",
        (run_id,),
    )
    ends = portfolio.month_ends(data)
    scenarios = scenarios[scenarios["trade_date"].isin(ends)]
    stable = convergence.stable_direction(scenarios, data[["bond_code", "trade_date", "close"]])
    return data, stable, scenarios, puts


def usable(data: pd.DataFrame, names) -> list[str]:
    """有足夠資料且會變動的變數。"""
    return [name for name in names if data[name].notna().mean() > 0.5 and data[name].nunique() > 1]


def rows_of(study: str, found: Fit) -> list[tuple]:
    table = found.table()
    return [
        (study, LABELS.get(name, name), *map(float, (row.coefficient, row.standard_error, row.low, row.high)), found.observations)
        for name, row in table.iterrows()
    ]


def reliable(found: Fit) -> bool:
    """樣本太少時，群聚標準誤可能算成 0，看起來像極為顯著，其實是無法估計。"""
    return bool((found.standard_errors > 1e-9).all())


def attempt(label: str, function):
    """樣本不足時略過這一項並印出原因，不用其他數字代替。"""
    try:
        found = function()
    except ValueError as error:
        print(f"{label}：無法估計，{error}", flush=True)
        return None
    if isinstance(found, Fit) and not reliable(found):
        print(f"{label}：無法估計，樣本太少，算不出標準誤", flush=True)
        return None
    return found


def average_deviations(data: pd.DataFrame, sample: pd.DataFrame, scenarios: pd.DataFrame) -> list[tuple]:
    """問題一：平均偏誤，以及換一種樣本、價格或參數設定後方向是否相同。"""
    allowed = ~data["call_condition_met"].fillna(False).astype(bool)
    untraded = sample["untraded_ratio"]
    # 沒有成交的日子以參考價代替，看「沒有交易」會不會被當成「定價錯誤」
    reference = data[allowed].assign(deviation=lambda d: d["close"].fillna(d["reference_price"]) / d["theoretical_price"] - 1)
    studies = {
        ("平均偏誤", "平均"): sample,
        ("平均偏誤：依成交頻率", "無成交日不到 10%"): sample[untraded < 0.1],
        ("平均偏誤：依成交頻率", "無成交日 10% 至 50%"): sample[(untraded >= 0.1) & (untraded < 0.5)],
        ("平均偏誤：依成交頻率", "無成交日 50% 以上"): sample[untraded >= 0.5],
        ("平均偏誤：換一種樣本或價格", "納入已達贖回條件的日子"): data,
        ("平均偏誤：換一種樣本或價格", f"當日至少成交 {MIN_TRADES} 筆"): sample[sample["trade_count"] >= MIN_TRADES],
        ("平均偏誤：換一種樣本或價格", "以成交均價計算"): sample.assign(deviation=sample["average_price"] / sample["theoretical_price"] - 1),
    }
    if data["reference_price"].notna().any():
        studies["平均偏誤：換一種樣本或價格", "未成交日改用參考價"] = reference
    result = []
    for (study, variable), rows in studies.items():
        found = attempt(f"{study} {variable}", lambda rows=rows: mean(rows, "deviation"))
        if found:
            result.append((study, variable, *found))
    closes = sample[["bond_code", "trade_date", "close"]]
    grid = scenarios.merge(closes, on=["bond_code", "trade_date"])
    grid["deviation"] = grid["close"] / grid["theoretical_price"] - 1
    for (volatility, spread), rows in grid.groupby(["volatility_change", "credit_spread_change"]):
        name = f"波動度 {volatility * 100:+.0f}、利差 {spread * 100:+.0f} 個百分點"
        # 每月一次，間隔已經夠長，只計入相鄰一個月的相關
        found = attempt(f"平均偏誤 {name}", lambda rows=rows: mean(rows, "deviation", lags=1))
        if found:
            result.append(("平均偏誤：月底換一組參數", name, *found))
    return result


def standardized(data: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    """極端值限制在 1% 到 99%，再標準化，係數是變動一個標準差的影響。"""
    data = data.copy()
    data[names] = data[names].astype(float)
    # 只有兩種值的變數不截斷，否則少見的那一種會消失
    wide = [name for name in names if data[name].nunique() > 2]
    data[wide] = data[wide].clip(data[wide].quantile(0.01), data[wide].quantile(0.99), axis=1)
    data[names] = (data[names] - data[names].mean()) / data[names].std()
    return data


def factor_regressions(sample: pd.DataFrame) -> tuple[list[tuple], dict]:
    """問題二。先放模型輸入，再加入其他變數；另加債券固定效果與各項穩健性檢驗。

    回傳（各項係數, 其他變數增加的解釋力）。
    """
    inputs, others = usable(sample, panel.MODEL_INPUTS), usable(sample, panel.OTHER_FACTORS)
    names = [*inputs, *others]
    complete = sample.dropna(subset=[*names, "deviation"])
    # 例如金融業沒有流動資產；報告要說明少了哪些債券
    print(f"影響因素：{sample['bond_code'].nunique()} 檔中有 {complete['bond_code'].nunique()} 檔的變數齊全，觀察值保留 {len(complete) / len(sample):.0%}", flush=True)
    day, both = ["trade_date"], ["bond_code", "trade_date"]
    swap = lambda new: [new if name == "put_pressure" else name for name in names]  # noqa: E731
    # 名稱: (樣本, 變數, 固定效果)
    specifications = {
        "影響因素：只有模型輸入": (complete, inputs, day),
        "影響因素：全部變數": (complete, names, day),
        "影響因素：同一檔債券隨時間的變化": (complete, names, both),
        # 處置期間的交易方式不同，排除後結果應該相近
        "影響因素：排除處置期間": (complete[~complete["on_alert"].astype(bool)], names, day),
        "影響因素：偏誤的幅度": (complete.assign(deviation=complete["deviation"].abs()), names, day),
        "影響因素：加入不流動性與價內外程度的交乘項": (complete, [*names, "amihud_moneyness"], day),
        "影響因素：以成交均價計算": (complete.assign(deviation=complete["average_price"] / complete["theoretical_price"] - 1), names, day),
        "賣回兌現壓力：只看可能被賣回的債券": (complete[complete["own_put"].fillna(False).astype(bool)], names, day),
        "賣回兌現壓力：不論轉換價值都計入": (complete, swap("put_pressure_all"), day),
        "賣回兌現壓力：改用是否超過營運資金": (complete, swap("put_over_working_capital"), day),
    }
    if "put_pressure" not in names:
        specifications = {name: item for name, item in specifications.items() if not name.startswith("賣回兌現壓力")}
    if not {"amihud", "moneyness"} <= set(names):
        del specifications["影響因素：加入不流動性與價內外程度的交乘項"]
    result, fits = [], {}
    for study, (data, wanted, absorb) in specifications.items():

        def estimate(data=data, wanted=wanted, absorb=absorb):
            data = data.dropna(subset=[*wanted, "deviation"])
            if data.empty:
                raise ValueError("沒有資料")
            wanted = usable(data, wanted)
            data = standardized(data, wanted)
            return fit(data, "deviation", identified(data, wanted, absorb), absorb=absorb)

        found = attempt(study, estimate)
        if found:
            fits[study] = found
            result += rows_of(study, found)
    explained = {}
    small, full = fits.get("影響因素：只有模型輸入"), fits.get("影響因素：全部變數")
    if small and full:
        extra = [name for name in others if name in full.names]
        explained = {"model_inputs": round(small.r_squared, 4), "all": round(full.r_squared, 4)}
        print(f"解釋力（扣除日期後）：模型輸入 {small.r_squared:.1%}，加入其他變數 {full.r_squared:.1%}", flush=True)
        if extra:
            statistic, p = full.wald(extra)
            explained |= {"joint_f": round(statistic, 3), "joint_p": round(p, 4)}
            print(f"其他變數聯合檢定 p = {p:.3f}", flush=True)
    return result, explained


def put_date_results(data: pd.DataFrame, sample: pd.DataFrame, puts: pd.DataFrame) -> list[tuple]:
    """賣回日前後與對照組的差距，以及賣回兌現壓力高低兩組在賣回日前的收斂。"""
    main = data.assign(deviation=data["deviation"].where(data.index.isin(sample.index)))
    rows, counts = put_dates.windows(main, puts)
    print(
        f"賣回日 {counts['events']} 個：基準期間有成交 {counts['traded_before']} 個，找到對照組 {counts['matched']} 個，"
        f"賣回日後仍有成交 {counts['traded_after']} 個",
        flush=True,
    )
    result = []
    for column, study in (("gap", "賣回日前後：偏誤與對照組的差距"), ("size_gap", "賣回日前後：偏誤幅度與對照組的差距")):
        result += [(study, name, *found) for name, found in put_dates.change_around_put(rows, column).items()]
    horizon = 20
    prepared = convergence.prepare(data, horizon)
    prepared = prepared[prepared.index.isin(sample.index)]
    left = put_dates.days_to_put(data, puts).reindex(prepared.index)
    # 期滿日也要在賣回日以前
    near = prepared[(left >= horizon) & (left <= put_dates.WINDOW) & prepared["put_pressure"].notna()].copy()
    near["high_pressure"] = (near["put_pressure"] > near.groupby("trade_date")["put_pressure"].transform("median")).astype(float)
    label = "賣回日前的收斂：速度與賣回兌現壓力"
    found = attempt(label, lambda: convergence.interaction(near, horizon, "high_pressure"))
    if found:
        names = {"moderator": "賣回兌現壓力較高", "deviation_x": "偏誤 × 賣回兌現壓力較高"}
        result += [(label, names.get(v, v), *rest) for _, v, *rest in rows_of(label, found)]
    return result


def stock_comparison(data: pd.DataFrame) -> list[tuple]:
    """問題四。"""
    result = []
    for label, weekly in (("日報酬", False), ("週報酬", True)):
        returns = participation.paired_returns(data, weekly=weekly)
        parts = {f"股債參與程度：{label}": returns}
        if not weekly:
            parts |= {f"股債參與程度：{name}": rows for name, rows in participation.groups(returns).items()}
        for study, rows in parts.items():
            found = attempt(study, lambda rows=rows: participation.asymmetry(rows))
            if not found:
                continue
            both, difference = found
            if not reliable(both):
                continue
            result += [(study, {"up": "上漲", "down": "下跌"}[v], *rest) for _, v, *rest in rows_of(study, both)]
            values = (float(difference[c]) for c in ("coefficient", "standard_error", "low", "high"))
            result.append((study, "上漲減下跌", *values, both.observations))
        models = attempt(f"與模型比較 {label}", lambda returns=returns: participation.against_model(returns)) or {}
        for name, found in models.items():
            if not reliable(found):
                continue
            study = f"股債參與程度（{label}）：{name}"
            names = {"up": "上漲", "down": "下跌", "delta_up": "上漲", "delta_down": "下跌"}
            result += [(study, names[v], *rest) for _, v, *rest in rows_of(study, found)]
    table = attempt("報酬與風險", lambda: participation.risk_comparison(data))
    if table is not None:
        for name, row in table.iterrows():
            measure, side = name.split("：")
            result.append((f"報酬與風險：{measure}", side, *(float(row[c]) for c in ("coefficient", "standard_error", "low", "high")), int(row["bonds"])))
    return result


def convergence_results(sample_panel: pd.DataFrame, sample: pd.DataFrame, stable: pd.DataFrame, horizon: int, fixed: pd.DataFrame | None = None):
    """回傳（網站用的分組係數, 其他檢驗的係數）。樣本不足時略過該項並印出原因。"""
    if fixed is not None:
        # 左合併不改變列的順序，索引仍和 sample 對得上
        sample_panel = sample_panel.merge(fixed, on=["bond_code", "trade_date"], how="left").set_axis(sample_panel.index)
    prepared = convergence.prepare(sample_panel, horizon)
    prepared = prepared[prepared.index.isin(sample.index)]
    prepared = prepared.merge(stable, on=["bond_code", "trade_date"], how="left")
    liquid = prepared["untraded_ratio"] <= prepared["untraded_ratio"].median()
    tight = prepared["credit_spread"] <= prepared["credit_spread"].median()
    known = prepared["untraded_ratio"].notna()
    groups = {
        "all": prepared,
        "liquid": prepared[known & liquid],
        "illiquid": prepared[known & ~liquid],
        "low_spread": prepared[tight],
        "high_spread": prepared[~tight],
        "stable": prepared[prepared["stable"] == 1],
        "unstable": prepared[prepared["stable"] == 0],
    }
    estimates, checks = [], []
    controls = usable(prepared, ("moneyness", "years_to_maturity", "credit_spread", "volatility", "untraded_ratio", "log_amount", "momentum"))

    for name, data in groups.items():
        found = attempt(f"{horizon} 日 {name}", lambda data=data: convergence.estimate(data, horizon))
        if found:
            row = found.table().iloc[0]
            values = (float(row[c]) for c in ("coefficient", "standard_error"))
            estimates.append((horizon, name, *values, found.observations, float(row["low"]), float(row["high"])))
    others = {
        "不重疊樣本": lambda: convergence.without_overlap(prepared, horizon),
        "以前一日偏誤為解釋變數": lambda: convergence.estimate(prepared, horizon, regressor="previous_deviation"),
        "排除處置期間": lambda: convergence.estimate(prepared[~prepared["on_alert"].astype(bool)], horizon),
        "加入控制變數": lambda: convergence.estimate(standardized(prepared, controls), horizon, controls),
    }
    if fixed is not None:
        others["波動度固定在期初"] = lambda: convergence.estimate(prepared, horizon, outcome="fixed_change")
    for name, run in others.items():
        found = attempt(f"{horizon} 日 {name}", run)
        if found:
            checks += rows_of(f"{horizon} 日收斂：{name}", found)
    for moderator in ("untraded_ratio", "credit_spread", "stable"):
        label = LABELS[moderator]
        found = attempt(f"{horizon} 日 收斂速度與{label}", lambda m=moderator: convergence.interaction(prepared, horizon, m))
        if found:
            names = {"moderator": label, "deviation_x": f"偏誤 × {label}"}
            checks += [(study, names.get(v, v), *rest) for study, v, *rest in rows_of(f"{horizon} 日收斂：速度與{label}", found)]
    for size, found in convergence.similar_size(prepared, horizon, "stable").items():
        if not reliable(found):
            continue
        names = {"moderator": LABELS["stable"], "deviation_x": f"偏誤 × {LABELS['stable']}"}
        study = f"{horizon} 日收斂：偏誤幅度{size}的債券"
        checks += [(study, names.get(v, v), *rest) for _, v, *rest in rows_of(study, found)]
    parts = attempt(f"{horizon} 日 拆解", lambda: convergence.who_corrects(prepared, horizon))
    if parts is not None and (parts["standard_error"] > 1e-9).all():
        count = int(prepared[["log_change", "log_deviation"]].notna().all(axis=1).sum())
        names = {"log_change": "合計", "market_change": "市價變動", "model_change": "理論價變動"}
        checks += [
            (f"{horizon} 日收斂：由誰修正", names[name], *map(float, (r.coefficient, r.standard_error, r.low, r.high)), count)
            for name, r in parts.iterrows()
        ]
    return estimates, checks


def new_run(conn, kind: str, commit: str, parameters: dict, train_end: date | None) -> int:
    return conn.execute(
        """insert into core.model_run (kind, model_version, git_commit, parameters, train_end_date)
           values (%s, %s, %s, %s::jsonb, %s) returning model_run_id""",
        (kind, STUDY_VERSION, commit, json.dumps(parameters, ensure_ascii=False), train_end),
    ).fetchone()[0]


def save_many(conn, table: str, columns: str, run_id: int, rows) -> None:
    marks = ", ".join(["%s"] * (columns.count(",") + 2))
    with conn.cursor() as cursor:
        cursor.executemany(f"insert into core.{table} (model_run_id, {columns}) values ({marks})", [(run_id, *row) for row in rows])


def explanations(boosted: learning.Boosted, sample: pd.DataFrame, ends: np.ndarray) -> tuple[list, list]:
    """每檔最新一天與每月底的預測與 SHAP；全部保留會佔用太多空間。"""
    latest = sample.groupby("bond_code")["trade_date"].transform("max") == sample["trade_date"]
    chosen = sample[latest | sample["trade_date"].isin(ends)]
    shap, base = boosted.explain(chosen)
    # 四捨五入到資料表的小數位後，預測值仍要等於基準加上各項
    shap, base = shap.round(8), round(base, 8)
    keys = list(zip(chosen["bond_code"], chosen["trade_date"], strict=True))
    predictions = [(*key, base, float(total)) for key, total in zip(keys, (base + shap.sum(axis=1)).round(8), strict=True)]
    contributions = [
        (*key, LABELS[name], None if np.isnan(value) else float(value), float(share))
        for name in shap.columns
        for key, value, share in zip(keys, chosen[name].astype(float), shap[name], strict=True)
    ]
    return predictions, contributions


def run(
    conn,
    *,
    train_end: date,
    validation_end: date,
    volatility_days: int,
    commit: str,
    final: bool = False,
    spread_set: str = "base",
    model: DefaultModel | None = None,
) -> dict[str, int]:
    """回傳新增的 model_run。全部成功才寫入。"""
    source = valuation_run(conn, volatility_days, spread_set, model)
    data, stable, scenarios, puts = load(conn, source)
    sample = panel.main_sample(data)
    features = [*usable(sample, panel.MODEL_INPUTS), *usable(sample, panel.OTHER_FACTORS)]
    regressions = average_deviations(data, sample, scenarios)
    factors, explained = factor_regressions(sample)
    regressions += factors
    parameters = {"valuation_run": source, "volatility_days": volatility_days, "spread_set": spread_set, **formula.parameters(model), "features": features, "final": final,
                  "train_end": str(train_end), "validation_end": str(validation_end), "explained": explained}  # fmt: skip
    estimates, portfolios = [], []
    for horizon in HORIZONS:
        found, checks = convergence_results(data, sample, stable, horizon, fixed_prices(conn, volatility_days, horizon, spread_set, model))
        estimates += found
        regressions += checks
        try:
            months = portfolio.sort_returns(data.assign(deviation=data["deviation"].where(data.index.isin(sample.index))), horizon)
        except ValueError as error:
            print(f"{horizon} 日分組報酬：{error}", flush=True)
            continue
        summary = portfolio.summarize(months)
        print(f"{horizon} 日分組報酬：{summary['months'].max()} 個月，找不到期滿成交價 {summary['missing_share'].mean():.1%}", flush=True)
        portfolios += [(horizon, int(q), float(r.gross_return), float(r.net_return)) for q, r in summary.dropna().iterrows()]
    regressions += put_date_results(data, sample, puts)
    regressions += stock_comparison(data)

    split = learning.split_by_time(sample, train_end, validation_end)
    if final:
        comparison = learning.compare(split, features)
        boosted, scores = comparison.boosted, comparison.scores
        low, high = comparison.gain_interval
        print(f"線性模型的絕對誤差減 LightGBM：{comparison.gain:.5f}（95% 信賴區間 {low:.5f} 至 {high:.5f}）", flush=True)
        # 區間由重抽得到，不一定對稱；標準誤只由寬度換算，供參考
        error = max((high - low) / 3.92, 1e-12)
        gain = (comparison.gain, error, min(low, comparison.gain), max(high, comparison.gain))
        regressions.append(("模型比較：線性模型的誤差減 LightGBM 的誤差", "平均絕對誤差", *gain, comparison.observations))
        unseen = attempt("沒看過的公司", lambda: learning.unseen_issuers(sample, features, validation_end))
        if unseen is not None:
            scores = pd.concat([scores, unseen.rename(index=lambda name: f"{name}（沒看過的公司）")])
    else:
        boosted, scores = learning.Boosted(features).fit(split.train, split.validation, "deviation"), None
        print("沒有加 --final，不計算測試期的模型比較", flush=True)
    predictions, contributions = explanations(boosted, sample, portfolio.month_ends(data))

    with conn.transaction():
        study = new_run(conn, "study", commit, parameters, None)
        # LightGBM 用驗證期決定樹的數量，所以驗證期也算看過的資料
        deviation = new_run(conn, "deviation", commit, parameters, validation_end)
        save_many(conn, "convergence_estimate", "horizon_days, sample_group, beta, standard_error, observations, low, high", study, estimates)
        save_many(conn, "portfolio_return", "horizon_days, quintile, gross_return, net_return", study, portfolios)
        save_many(conn, "regression_estimate", "study, variable, coefficient, standard_error, low, high, observations", study, regressions)
        if scores is not None:
            rows = [(name, float(r.out_of_sample_r2), float(r.mean_absolute_error)) for name, r in scores.iterrows()]
            save_many(conn, "model_comparison", "model_name, out_of_sample_r2, mean_absolute_error", study, rows)
        save_many(conn, "deviation_prediction", "bond_code, trade_date, base_value, predicted_deviation", deviation, predictions)
        save_many(conn, "deviation_contribution", "bond_code, trade_date, feature, feature_value, shap_value", deviation, contributions)
    print(f"已寫入 study {study} 與 deviation {deviation}，預設不公開", flush=True)
    return {"study": study, "deviation": deviation}


def main() -> None:
    parser = argparse.ArgumentParser(description="估計影響因素、收斂與分組報酬並寫入 core")
    parser.add_argument("--train-end", type=date.fromisoformat, required=True)
    parser.add_argument("--validation-end", type=date.fromisoformat, required=True)
    parser.add_argument("--volatility-days", type=int, choices=(60, 120, 250), default=120)
    parser.add_argument("--spread-set", choices=("base", "low", "high"), default="base", help="使用哪一組信用利差的理論價")
    parser.add_argument("--final", action="store_true", help="模型已定案，計算測試期的比較（只能做一次）")
    formula.add_options(parser)
    options = parser.parse_args()
    model = formula.chosen(parser, options)
    if not os.environ.get("DATABASE_URL"):
        sys.exit("請設定 DATABASE_URL")
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, connect_timeout=30) as conn:
            run(conn, train_end=options.train_end, validation_end=options.validation_end,
                volatility_days=options.volatility_days, commit=commit, final=options.final, spread_set=options.spread_set, model=model)  # fmt: skip
    except psycopg.Error as error:
        sys.exit(f"資料庫錯誤 {type(error).__name__}")


if __name__ == "__main__":
    main()
