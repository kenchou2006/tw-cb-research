"""比較兩個理論價公式：理論價差多少、偏誤差多少、各假設的結論方向是否相同。只讀取資料庫，不寫入。

用法：DATABASE_URL=... python pipeline/compare_formulas.py [--volatility-days 60] [--spread-set low] [--recovery 0.4 --stock-drop 0.3]

執行帳號請用資料庫擁有者：valuation_writer 只能寫入迴歸結果，不能讀取。
要先用 value_bonds.py 算好兩組理論價；結論的部分另外要先用 run_study.py 各估計一次。還沒有的部分會說明缺什麼。
"""

from __future__ import annotations

import argparse
import os
import sys

import pandas as pd
import psycopg

import formula
from cb_analysis import agreement
from cb_analysis.regression import mean
from cb_pricing import DefaultModel
from run_study import query, valuation_run

# 輸入不同的日子（例如更正資料後只重算其中一組）不能比較，否則會把資料的差別當成公式的差別
PAIRS = """
select bond_code, trade_date, a.theoretical_price::float8 as main, b.theoretical_price::float8 as second,
       (100 * a.stock_price / a.conversion_price)::float8 as conversion_value, a.call_condition_met, p.close::float8,
       a.bond_code is null or b.bond_code is null as one_side,
       coalesce((a.stock_price, a.conversion_price, a.credit_spread, a.call_condition_met)
                  is distinct from (b.stock_price, b.conversion_price, b.credit_spread, b.call_condition_met)
                or abs(a.volatility - b.volatility) > 0.000002 or abs(a.risk_free_rate - b.risk_free_rate) > 0.000002, false) as different_inputs
from (select * from core.valuation where model_run_id = %(main)s) a
full join (select * from core.valuation where model_run_id = %(second)s) b using (bond_code, trade_date)
left join core.bond_daily_price p using (bond_code, trade_date)
order by trade_date, bond_code
"""

# 事先定好的主要檢定，和 cb_analysis/README.md 的表相同：（假設, 說明, 檢定, 變數）
CHECKS = (
    ("H1", "平均偏誤", "平均偏誤", "平均"),
    ("H2a", "無成交日比例與偏誤幅度", "影響因素：偏誤的幅度", "無成交日比例"),
    ("H2a", "成交金額與偏誤幅度", "影響因素：偏誤的幅度", "成交金額"),
    ("H2a", "不流動性與偏誤幅度", "影響因素：偏誤的幅度", "不流動性"),
    ("H2b", "賣回兌現壓力與偏誤", "賣回兌現壓力：只看可能被賣回的債券", "賣回兌現壓力"),
    ("H2c", "線性模型的誤差減 LightGBM", "模型比較：線性模型的誤差減 LightGBM 的誤差", "平均絕對誤差"),
    ("H3a", "20 日收斂係數", "20 日收斂", "β"),
    ("H3a", "無成交日比例對收斂的影響", "20 日收斂：速度與無成交日比例", "偏誤 × 無成交日比例"),
    ("H3b", "偏誤方向穩定對收斂的影響", "20 日收斂：速度與偏誤方向穩定", "偏誤 × 偏誤方向穩定"),
    ("H3c", "賣回兌現壓力對收斂的影響", "賣回日前的收斂：速度與賣回兌現壓力", "偏誤 × 賣回兌現壓力較高"),
    ("H4", "上漲減下跌的參與程度", "股債參與程度：日報酬", "上漲減下跌"),
    ("H4", "上漲時實際減模型", "股債參與程度（日報酬）：實際減模型", "上漲"),
    ("H4", "下跌時實際減模型", "股債參與程度（日報酬）：實際減模型", "下跌"),
)
GRID = "平均偏誤：月底換一組參數"


def load(conn, main: int, second: int) -> tuple[pd.DataFrame, dict[str, int]]:
    """（兩邊都有結果且輸入相同的每檔每天, 沒有列入的筆數）。"""
    data = query(conn, PAIRS, {"main": main, "second": second})
    data["close"] = data["close"].astype(float)
    one_side = data.pop("one_side").astype(bool)
    different = data.pop("different_inputs").astype(bool) & ~one_side
    counts = {"one_side": int(one_side.sum()), "different_inputs": int(different.sum())}
    return data[~one_side & ~different].reset_index(drop=True), counts


def latest_study(conn, valuation: int) -> tuple[int, dict] | None:
    return conn.execute(
        """select model_run_id, parameters from core.model_run
           where kind = 'study' and (parameters->>'valuation_run')::bigint = %s order by model_run_id desc limit 1""",
        (valuation,),
    ).fetchone()


def estimates(conn, study: int) -> dict[tuple[str, str], tuple[tuple[float, float, float], int]]:
    """{（檢定, 變數）: （（係數, 下限, 上限）, 觀察值）}。"""
    rows = conn.execute(
        """select study, variable, coefficient::float8, low::float8, high::float8, observations from core.regression_estimate where model_run_id = %(run)s
           union all
           select horizon_days || ' 日收斂', 'β', beta::float8, low::float8, high::float8, observations from core.convergence_estimate
           where model_run_id = %(run)s and sample_group = 'all'""",
        {"run": study},
    )
    return {(name, variable): ((value, low, high), count) for name, variable, value, low, high, count in rows}


def interval(found: tuple[float, float, float]) -> str:
    value, low, high = found
    return f"{value:+.4f}（{low:+.4f} 至 {high:+.4f}）"


def show_prices(pairs: pd.DataFrame) -> None:
    print("\n理論價相差多少（第二個公式減主要公式，每百元面額）")
    for name, row in agreement.price_differences(pairs).iterrows():
        print(
            f"  {name}：{row['rows']:,.0f} 筆、{row['bonds']:.0f} 檔，平均 {row['mean']:+.2f} 元，"
            f"九成在 {row['low']:+.2f} 至 {row['high']:+.2f} 元，最大相差 {row['largest']:.2f} 元"
        )


def show_deviations(pairs: pd.DataFrame) -> None:
    print("\n偏誤相差多少（市價 ÷ 理論價 − 1；只用有成交且未達贖回條件的日子）")
    data = agreement.deviations(pairs)
    if data.empty:
        print("  還不能比較：沒有可轉債行情")
        return
    for column, label in (("main", "主要公式平均"), ("second", "第二個公式平均"), ("difference", "第二個減主要")):
        try:
            value, _, low, high, count = mean(data, column)
        except ValueError as error:
            print(f"  {label}：無法估計，{error}")
            continue
        print(f"  {label}：{value:+.2%}（95% 信賴區間 {low:+.2%} 至 {high:+.2%}，{count:,} 筆）")
    print(f"  正負號相同的比例：{agreement.same_direction(data):.1%}")
    correlation, days = agreement.rank_correlation(data)
    if days:
        print(f"  同一天各債券的偏誤排序，相關係數平均 {correlation:.3f}（{days} 天；1 表示排序完全相同）")


def show_conclusions(conn, runs: tuple[int, int], commands: tuple[str, str]) -> None:
    print("\n各假設的主要檢定（括號是 95% 信賴區間，不含 0 才算看得出方向）")
    studies = [latest_study(conn, run) for run in runs]
    for label, study, command in zip(("主要公式", "第二個公式"), studies, commands, strict=True):
        if study is None:
            print(f"  {label}尚未估計，請先執行 run_study.py{command}")
    if None in studies:
        return
    main, second = (estimates(conn, study) for study, _ in studies)
    settings = [{key: parameters.get(key) for key in ("train_end", "validation_end", "final")} for _, parameters in studies]
    if settings[0] != settings[1]:
        print("  注意：兩次估計的訓練期、驗證期或 --final 不同，H2c 不能直接比較")
    for hypothesis, label, *key in CHECKS:
        found = [results.get(tuple(key)) for results in (main, second)]
        if None in found:
            print(f"  {hypothesis} {label}：沒有結果（樣本不足、變數沒有變動，或沒有加 --final）")
            continue
        (first, first_count), (other, other_count) = found
        note = "" if first_count == other_count else f"；筆數不同（{first_count:,} 與 {other_count:,}）"
        print(f"  {hypothesis} {label}：主要 {interval(first)}，第二個 {interval(other)}{note} → {agreement.verdict(first, other)}")
    for label, results in (("主要公式", main), ("第二個公式", second)):
        average = results.get(("平均偏誤", "平均"))
        grid = [value for (name, _), ((value, _, _), _) in results.items() if name == GRID]
        if average and grid:
            same = sum((value > 0) == (average[0][0] > 0) for value in grid)
            print(f"  H1 換一組波動度與利差，{label}：{len(grid)} 種設定中有 {same} 種和平均偏誤同方向")


def run(conn, *, volatility_days: int, spread_set: str, model: DefaultModel) -> None:
    runs = tuple(valuation_run(conn, volatility_days, spread_set, which) for which in (None, model))
    print(f"波動度 {volatility_days} 日、利差 {spread_set}；第二個公式：回收率 {model.recovery}、違約時股價下跌 {model.stock_drop}")
    pairs, counts = load(conn, *runs)
    if counts["one_side"]:
        print(f"只有一個公式有結果的 {counts['one_side']:,} 筆不列入理論價與偏誤的比較")
    if counts["different_inputs"]:
        print(f"輸入不同的 {counts['different_inputs']:,} 筆不列入，請對兩個公式都執行 value_bonds.py --recompute")
    if pairs.empty:
        sys.exit("沒有兩個公式都算過的同一檔同一天")
    show_prices(pairs)
    show_deviations(pairs)
    common = f" --volatility-days {volatility_days} --spread-set {spread_set}"
    show_conclusions(conn, runs, tuple(common + formula.arguments(which) for which in (None, model)))


def main() -> None:
    parser = argparse.ArgumentParser(description="比較兩個理論價公式的結果")
    parser.add_argument("--volatility-days", type=int, choices=(60, 120, 250), default=120)
    parser.add_argument("--spread-set", choices=("base", "low", "high"), default="base")
    formula.add_settings(parser)
    options = parser.parse_args()
    model = formula.second(parser, options)
    if not os.environ.get("DATABASE_URL"):
        sys.exit("請設定 DATABASE_URL")
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, connect_timeout=30) as conn:
            # 用擁有者帳號執行，所以限制成唯讀
            conn.execute("set default_transaction_read_only = on")
            run(conn, volatility_days=options.volatility_days, spread_set=options.spread_set, model=model)
    except psycopg.Error as error:
        sys.exit(f"資料庫錯誤 {type(error).__name__}")


if __name__ == "__main__":
    main()
