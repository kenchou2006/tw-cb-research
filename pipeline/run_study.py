"""用 core 的行情與理論價，計算影響因素、收斂、分組報酬與模型比較，並寫回 core。

用法：
  DATABASE_URL=... python pipeline/run_study.py --train-end 2027-07-31 --validation-end 2027-08-31 [--volatility-days 60]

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

from cb_analysis import convergence, learning, panel, participation, portfolio
from cb_analysis.regression import Fit, fit, identified

STUDY_VERSION = "study-1"
HORIZONS = (20, 60)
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
       exists (select from core.stock_alert a where a.stock_id = b.stock_id
               and p.trade_date between a.start_date and a.end_date) as on_alert,
       v.theoretical_price::float8, v.call_condition_met, v.volatility::float8, v.credit_spread::float8,
       s.close::float8 as stock_price, (s.close * s.adjustment_factor)::float8 as stock_adjusted_close,
       c.price::float8 as conversion_price, b.maturity_date, b.is_secured,
       (select min(x.put_date) from core.put_schedule x where x.bond_code = b.bond_code and x.put_date >= p.trade_date) as next_put_date,
       (select x.outstanding_amount / b.issue_amount from core.bond_balance x
        where x.bond_code = b.bond_code and x.as_of_date <= p.trade_date
        order by x.as_of_date desc limit 1)::float8 as outstanding_ratio,
       f.debt_ratio::float8, f.current_ratio::float8, f.operating_margin::float8, f.current_assets::float8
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
         x.operating_income / nullif(x.revenue, 0) as operating_margin, x.current_assets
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
    """同一家公司未來 12 個月可能被賣回的金額上限 ÷ 流動資產。

    只計入轉換價值低於賣回價的債券，因為較高時投資人多半會轉換。缺少任何一項時是空值。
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
    pairs["unknown"] = pairs["amount"].isna()
    company = pairs.groupby(["stock_id", "trade_date"])
    total = company["amount"].sum().mask(company["unknown"].any()).rename("put_amount")
    data = daily.join(total, on=["stock_id", "trade_date"])
    return data.assign(put_pressure=data["put_amount"] / data["current_assets"])


def find_run(conn, volatility_days: int, lag: int = 0) -> int | None:
    row = conn.execute(
        """select model_run_id from core.model_run where kind = 'valuation' and (parameters->>'volatility_days')::int = %s
             and coalesce((parameters->>'volatility_lag')::int, 0) = %s order by model_run_id desc limit 1""",
        (volatility_days, lag),
    ).fetchone()
    return row and row[0]


def valuation_run(conn, volatility_days: int) -> int:
    found = find_run(conn, volatility_days)
    if found is None:
        sys.exit(f"沒有以 {volatility_days} 日波動度計算的理論價，請先執行 value_bonds.py")
    return found


def fixed_prices(conn, volatility_days: int, horizon: int) -> pd.DataFrame | None:
    """用 horizon 個交易日之前的波動度算出的理論價；還沒計算時回傳 None。"""
    found = find_run(conn, volatility_days, horizon)
    if found is None:
        print(f"{horizon} 日 固定波動度：略過，請先執行 value_bonds.py --volatility-lag {horizon}", flush=True)
        return None
    return query(
        conn,
        "select bond_code, trade_date, theoretical_price::float8 as fixed_price from core.valuation where model_run_id = %s",
        (found,),
    )


def load(conn, run_id: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """回傳（整理好變數的每日資料, 月底偏誤方向是否穩定）。"""
    daily = query(conn, DAILY, {"run": run_id})
    if daily.empty or daily["theoretical_price"].notna().sum() == 0:
        sys.exit("沒有同時具備可轉債行情與理論價的資料，還不能估計")
    amounts = query(conn, "select bond_code, issue_amount::float8 from core.bond").set_index("bond_code")["issue_amount"]
    daily["outstanding_amount"] = daily["outstanding_ratio"] * daily["bond_code"].map(amounts)
    data = panel.build(add_put_pressure(daily, query(conn, PUTS)))
    scenarios = query(
        conn,
        """select bond_code, trade_date, theoretical_price::float8 from core.valuation_scenario
           where model_run_id = %s and stock_change = 0""",
        (run_id,),
    )
    ends = portfolio.month_ends(data)
    stable = convergence.stable_direction(scenarios[scenarios["trade_date"].isin(ends)], data[["bond_code", "trade_date", "close"]])
    return data, stable


def usable(data: pd.DataFrame, names) -> list[str]:
    """有足夠資料且會變動的變數。"""
    return [name for name in names if data[name].notna().mean() > 0.5 and data[name].nunique() > 1]


def rows_of(study: str, found: Fit) -> list[tuple]:
    table = found.table()
    return [
        (study, LABELS.get(name, name), *map(float, (row.coefficient, row.standard_error, row.low, row.high)), found.observations)
        for name, row in table.iterrows()
    ]


def factor_regressions(sample: pd.DataFrame) -> list[tuple]:
    """先放模型輸入，再加入其他變數；另加債券固定效果。變數先標準化，係數是變動一個標準差的影響。"""
    inputs, others = usable(sample, panel.MODEL_INPUTS), usable(sample, panel.OTHER_FACTORS)
    names = [*inputs, *others]
    data = sample.dropna(subset=[*names, "deviation"]).copy()
    data[names] = data[names].clip(data[names].quantile(0.01), data[names].quantile(0.99), axis=1)
    data[names] = (data[names] - data[names].mean()) / data[names].std()
    result = [("平均偏誤", "平均", *average(data), len(data))]
    specifications = {
        "影響因素：只有模型輸入": (inputs, ["trade_date"]),
        "影響因素：全部變數": (names, ["trade_date"]),
        "影響因素：同一檔債券隨時間的變化": (names, ["bond_code", "trade_date"]),
    }
    samples = {study: data for study in specifications}
    # 處置期間的交易方式不同，排除後結果應該相近
    specifications["影響因素：排除處置期間"] = (names, ["trade_date"])
    samples["影響因素：排除處置期間"] = data[~data["on_alert"].astype(bool)]
    for study, (wanted, absorb) in specifications.items():
        used = identified(samples[study], wanted, absorb)
        if used:
            result += rows_of(study, fit(samples[study], "deviation", used, absorb=absorb))
    return result


def average(data: pd.DataFrame) -> tuple[float, float, float, float]:
    """平均偏誤與雙向群聚的信賴區間：對常數迴歸，等於把常數當成唯一變數。"""
    from scipy import stats

    from cb_analysis.regression import cluster_meat, codes, positive

    y = data["deviation"].to_numpy(float)
    residual = (y - y.mean())[:, None]
    bonds, dates = codes(data["bond_code"]), codes(data["trade_date"])
    meat = cluster_meat(residual, bonds) + cluster_meat(residual, dates) - residual.T @ residual
    error = float(np.sqrt(positive(meat)[0, 0])) / len(y)
    width = float(stats.t.ppf(0.975, min(bonds.max(), dates.max()))) * error
    return float(y.mean()), error, float(y.mean() - width), float(y.mean() + width)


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

    def attempt(label, run):
        try:
            return run()
        except ValueError as error:
            print(f"{horizon} 日 {label}：無法估計，{error}", flush=True)
            return None

    for name, data in groups.items():
        found = attempt(name, lambda data=data: convergence.estimate(data, horizon))
        if found:
            row = found.table().iloc[0]
            values = (float(row[c]) for c in ("coefficient", "standard_error"))
            estimates.append((horizon, name, *values, found.observations, float(row["low"]), float(row["high"])))
    others = {
        "不重疊樣本": lambda: convergence.without_overlap(prepared, horizon),
        "以前一日偏誤為解釋變數": lambda: convergence.estimate(prepared, horizon, regressor="previous_deviation"),
        "排除處置期間": lambda: convergence.estimate(prepared[~prepared["on_alert"].astype(bool)], horizon),
    }
    if fixed is not None:
        others["波動度固定在期初"] = lambda: convergence.estimate(prepared, horizon, outcome="fixed_change")
    for name, run in others.items():
        found = attempt(name, run)
        if found:
            checks += rows_of(f"{horizon} 日收斂：{name}", found)
    for moderator in ("untraded_ratio", "credit_spread", "stable"):
        label = LABELS[moderator]
        found = attempt(f"收斂速度與{label}", lambda m=moderator: convergence.interaction(prepared, horizon, m))
        if found:
            names = {"moderator": label, "deviation_x": f"偏誤 × {label}"}
            checks += [(study, names.get(v, v), *rest) for study, v, *rest in rows_of(f"{horizon} 日收斂：速度與{label}", found)]
    for size, found in convergence.similar_size(prepared, horizon, "stable").items():
        names = {"moderator": LABELS["stable"], "deviation_x": f"偏誤 × {LABELS['stable']}"}
        study = f"{horizon} 日收斂：偏誤幅度{size}的債券"
        checks += [(study, names.get(v, v), *rest) for _, v, *rest in rows_of(study, found)]
    parts = attempt("拆解", lambda: convergence.who_corrects(prepared, horizon))
    if parts is not None:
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


def run(conn, *, train_end: date, validation_end: date, volatility_days: int, commit: str, final: bool = False) -> dict[str, int]:
    """回傳新增的 model_run。全部成功才寫入。"""
    source = valuation_run(conn, volatility_days)
    data, stable = load(conn, source)
    sample = panel.main_sample(data)
    features = [*usable(sample, panel.MODEL_INPUTS), *usable(sample, panel.OTHER_FACTORS)]
    parameters = {"valuation_run": source, "volatility_days": volatility_days, "features": features, "final": final,
                  "validation_end": str(validation_end)}  # fmt: skip
    regressions = factor_regressions(sample)
    estimates, portfolios = [], []
    for horizon in HORIZONS:
        found, checks = convergence_results(data, sample, stable, horizon, fixed_prices(conn, volatility_days, horizon))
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
    for label, weekly in (("日報酬", False), ("週報酬", True)):
        both, difference = participation.asymmetry(participation.paired_returns(data, weekly=weekly))
        regressions += [(study, {"up": "上漲", "down": "下跌"}[v], *rest) for study, v, *rest in rows_of(f"股債參與程度：{label}", both)]
        values = (float(difference[c]) for c in ("coefficient", "standard_error", "low", "high"))
        regressions.append((f"股債參與程度：{label}", "上漲減下跌", *values, both.observations))

    split = learning.split_by_time(sample, train_end, validation_end)
    if final:
        comparison = learning.compare(split, features)
        boosted, scores = comparison.boosted, comparison.scores
        low, high = comparison.gain_interval
        print(f"線性模型的絕對誤差減 LightGBM：{comparison.gain:.5f}（95% 信賴區間 {low:.5f} 至 {high:.5f}）", flush=True)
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
    parser.add_argument("--final", action="store_true", help="模型已定案，計算測試期的比較（只能做一次）")
    options = parser.parse_args()
    if not os.environ.get("DATABASE_URL"):
        sys.exit("請設定 DATABASE_URL")
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, connect_timeout=30) as conn:
            run(conn, train_end=options.train_end, validation_end=options.validation_end,
                volatility_days=options.volatility_days, commit=commit, final=options.final)  # fmt: skip
    except psycopg.Error as error:
        sys.exit(f"資料庫錯誤 {type(error).__name__}")


if __name__ == "__main__":
    main()
