"""分析程式的測試。資料全部是模擬的，正確答案由模擬時的設定決定。"""

import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("scipy")
pytest.importorskip("lightgbm")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cb_analysis import agreement, convergence, learning, panel, participation, portfolio, put_dates  # noqa: E402
from cb_analysis.regression import fit, identified, mean  # noqa: E402


def market(bonds=60, days=300, *, speed=0.03, seed=0, untraded=0.0, group=None, noise=0.006):
    """偏誤是均值回歸的隨機過程：每天修正 speed 比例。group 為每檔債券各自的修正速度。"""
    rng = np.random.default_rng(seed)
    speeds = np.full(bonds, speed) if group is None else group
    deviation = np.zeros((days, bonds))
    deviation[0] = rng.normal(0, 0.05, bonds)
    for t in range(1, days):
        deviation[t] = deviation[t - 1] * (1 - speeds) + rng.normal(0, noise, bonds)
    stock = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, (days, bonds)), axis=0))
    model = 100 + 30 * np.tanh(stock / 50 - 1)
    calendar = pd.bdate_range("2027-01-04", periods=days).date
    close = model * (1 + deviation)
    data = pd.DataFrame({
        "bond_code": np.tile([f"B{i:03}" for i in range(bonds)], days),
        "stock_id": np.tile([f"S{i:03}" for i in range(bonds)], days),
        "trade_date": np.repeat(calendar, bonds),
        "close": close.ravel(),
        "high": close.ravel() * 1.002,
        "low": close.ravel() * 0.998,
        "volume": 100.0,
        "theoretical_price": model.ravel(),
        "stock_price": stock.ravel(),
        "stock_adjusted_close": stock.ravel(),
        "conversion_price": 50.0,
        "volatility": np.tile(rng.uniform(0.2, 0.5, bonds), days),
        "credit_spread": np.tile(rng.uniform(0.01, 0.04, bonds), days),
        "maturity_date": date(2029, 12, 31),
        "next_put_date": [date(2028, 6, 30) if i % 2 else None for i in range(bonds)] * days,
        "outstanding_ratio": 0.8,
        "is_secured": np.tile(np.arange(bonds) % 3 == 0, days),
        "debt_ratio": np.tile(rng.uniform(0.2, 0.8, bonds), days),
        "current_ratio": np.tile(rng.uniform(0.5, 3, bonds), days),
        "operating_margin": np.tile(rng.normal(0.05, 0.1, bonds), days),
        "put_pressure": np.tile(rng.uniform(0, 0.5, bonds), days),
    })  # fmt: skip
    data.loc[rng.random(len(data)) < untraded, ["close", "high", "low"]] = np.nan
    data.loc[data["close"].isna(), "volume"] = 0
    return data


# ---------------------------------------------------------------- 迴歸


def test_fixed_effects_and_clustering_match_a_direct_calculation():
    rng = np.random.default_rng(1)
    data = pd.DataFrame({"bond_code": np.repeat(np.arange(8), 12), "trade_date": np.tile(np.arange(12), 8)})
    data["x"], data["z"] = rng.normal(size=(2, len(data)))
    data["y"] = 2 * data["x"] - data["z"] + data["trade_date"] * 0.3 + rng.normal(size=len(data))
    found = fit(data, "y", ["x", "z"], absorb=["trade_date"])

    dummies = pd.get_dummies(data["trade_date"], dtype=float).to_numpy()
    design = np.column_stack([data["x"], data["z"], dummies])
    beta = np.linalg.lstsq(design, data["y"], rcond=None)[0]
    assert found.coefficients == pytest.approx(beta[:2])
    residual, bread = data["y"] - design @ beta, np.linalg.inv(design.T @ design)

    def meat(groups):
        size = len(np.unique(groups))
        sums = [design[groups == g].T @ residual[groups == g] for g in np.unique(groups)]
        return sum(np.outer(s, s) for s in sums) * size / (size - 1)

    total = meat(data["bond_code"]) + meat(data["trade_date"]) - meat(np.arange(len(data)))
    assert found.covariance == pytest.approx((bread @ total @ bread)[:2, :2], rel=1e-6)


def test_two_way_fixed_effects_match_dummies_in_an_unbalanced_panel():
    rng = np.random.default_rng(2)
    data = pd.DataFrame({"bond_code": np.repeat(np.arange(10), 15), "trade_date": np.tile(np.arange(15), 10)})
    data = data[rng.random(len(data)) < 0.7].copy()
    data["x"] = rng.normal(size=len(data)) + data["bond_code"]
    data["y"] = data["x"] + data["bond_code"] ** 2 + data["trade_date"] + rng.normal(size=len(data))
    found = fit(data, "y", ["x"], absorb=["bond_code", "trade_date"])
    design = np.column_stack([data["x"], pd.get_dummies(data["bond_code"], dtype=float), pd.get_dummies(data["trade_date"], dtype=float)])
    assert found.coefficients[0] == pytest.approx(np.linalg.lstsq(design, data["y"], rcond=None)[0][0])


def test_variables_absorbed_by_fixed_effects_are_found():
    data = pd.DataFrame({"bond_code": np.repeat(np.arange(5), 6), "trade_date": np.tile(np.arange(6), 5)})
    data["left"] = data["bond_code"] * 2.0 - data["trade_date"]
    data["free"] = data["bond_code"] * data["trade_date"] * 1.0
    assert identified(data, ["left", "free"], ["trade_date"]) == ["left", "free"]
    assert identified(data, ["left", "free"], ["bond_code", "trade_date"]) == ["free"]


def test_unusable_regressors_are_named():
    data = pd.DataFrame({"bond_code": [1, 1, 2, 2] * 3, "trade_date": list(range(6)) * 2, "y": np.arange(12.0), "x": np.arange(12.0) % 5})
    data["same"] = 1.0
    data["copy"] = data["x"] * 2
    with pytest.raises(ValueError, match="same"):
        fit(data, "y", ["x", "same"])
    with pytest.raises(ValueError, match="共線"):
        fit(data, "y", ["x", "copy"])


def test_confidence_intervals_cover_the_truth_when_periods_overlap_and_bonds_move_together():
    """結果跨 20 天且有共同衝擊時，95% 信賴區間應大致涵蓋真值；只看一般標準誤會嚴重低估。"""
    horizon, covered, draws = 20, 0, 120
    for seed in range(draws):
        rng = np.random.default_rng(seed)
        days, bonds = 400, 25
        common, loading = rng.normal(size=days + horizon), rng.normal(1, 0.5, bonds)
        shocks = common[:, None] * loading + rng.normal(size=(days + horizon, bonds))
        outcome = np.array([shocks[t : t + horizon].sum(axis=0) for t in range(days)])
        x = np.zeros((days, bonds))
        market_x = np.zeros(days)
        for t in range(1, days):
            market_x[t] = 0.9 * market_x[t - 1] + rng.normal()
            x[t] = 0.9 * x[t - 1] + rng.normal(size=bonds)
        data = pd.DataFrame({
            "bond_code": np.tile(np.arange(bonds), days), "trade_date": np.repeat(np.arange(days), bonds),
            "x": (x + market_x[:, None]).ravel(), "y": outcome.ravel(),
        })  # fmt: skip
        row = fit(data, "y", ["x"], overlap=horizon).table().iloc[0]
        covered += row["low"] <= 0 <= row["high"]
    assert covered / draws > 0.85


def test_month_end_observations_do_not_overlap_when_the_clock_is_given():
    """只有月底的資料，20 日變動並不重疊；不給 clock 會把相鄰月份當成相鄰交易日。"""
    data = convergence.prepare(panel.build(market(60, 420)), 20)
    ends = data[data["trade_date"].isin(portfolio.month_ends(data))]
    right = fit(ends, "change", ["deviation"], overlap=20, clock="day")
    wrong = fit(ends, "change", ["deviation"], overlap=20)
    assert right.degrees > 12 and wrong.degrees == 1


def test_average_interval_allows_for_market_wide_swings():
    """整個市場的偏誤一起慢慢變動、真正平均是 0 時，信賴區間仍應大致涵蓋 0。"""
    covered, narrow, draws = 0, 0, 150
    for seed in range(draws):
        rng = np.random.default_rng(seed)
        days, bonds = 240, 20
        market_wide = np.zeros(days)
        for t in range(1, days):
            market_wide[t] = 0.9 * market_wide[t - 1] + rng.normal(0, 0.01)
        data = pd.DataFrame({"bond_code": np.tile(np.arange(bonds), days), "trade_date": np.repeat(np.arange(days), bonds),
                             "m": np.repeat(market_wide, bonds) + rng.normal(0, 0.02, days * bonds)})  # fmt: skip
        for lags in (40, 0):
            _, _, low, high, _ = mean(data, "m", lags=lags)
            if lags:
                covered += low <= 0 <= high
            else:
                narrow += low <= 0 <= high
    assert covered / draws > 0.82 and narrow / draws < 0.6


# ---------------------------------------------------------------- 變數


def test_features_use_only_the_past():
    data = market(6, 120, untraded=0.3)
    cut = data["trade_date"].unique()[80]
    whole = panel.build(data)
    past = panel.build(data[data["trade_date"] <= cut])
    names = ["bond_code", "trade_date", *panel.MODEL_INPUTS, *panel.OTHER_FACTORS]
    expected = whole.loc[whole["trade_date"] <= cut, names].reset_index(drop=True)
    pd.testing.assert_frame_equal(past[names].reset_index(drop=True), expected)


def test_liquidity_measures():
    data = market(1, 100)
    data.loc[data.index % 4 == 3, ["close", "high", "low"]] = np.nan
    data.loc[data.index % 4 == 3, "volume"] = 0
    built = panel.build(data)
    last = built.iloc[-1]
    assert last["untraded_ratio"] == pytest.approx(0.25)
    window = data.iloc[-60:]
    assert last["log_amount"] == pytest.approx(np.log1p((window["volume"] * window["close"].fillna(0) * 1000).mean()))
    traded = data.dropna(subset=["close"])
    impact = traded["close"].pct_change().abs() / (traded["volume"] * traded["close"] / 1000)
    assert last["amihud"] == pytest.approx(np.log1p(impact[impact.index >= 40].mean() * 1e4))


def test_reported_amount_is_used_when_available():
    data = market(1, 100)
    data["amount"] = np.where(np.arange(100) < 50, 2e6, np.nan)
    built = panel.build(data)
    expected = np.where(np.arange(100) < 50, 2e6, data["volume"] * data["close"] * 1000)
    assert built["log_amount"].iloc[-1] == pytest.approx(np.log1p(expected[-60:].mean()))


def test_main_sample_excludes_untraded_and_callable_days():
    data = panel.build(market(4, 50, untraded=0.2))
    data["call_condition_met"] = data["bond_code"] == "B001"
    used = panel.main_sample(data)
    assert used["close"].notna().all() and "B001" not in set(used["bond_code"])


# ---------------------------------------------------------------- 收斂


def test_recovers_the_true_speed_of_convergence():
    data = convergence.prepare(panel.build(market(120, 500, speed=0.03)), 20)
    expected = 0.97**20 - 1
    for found in (convergence.estimate(data, 20), convergence.without_overlap(data, 20)):
        row = found.table().iloc[0]
        assert row["low"] < expected < row["high"]
        assert row["coefficient"] == pytest.approx(expected, abs=0.12)


def test_no_convergence_is_not_reported_as_convergence():
    """偏誤是隨機漫步時，係數應接近 0。"""
    data = convergence.prepare(panel.build(market(120, 500, speed=0.0)), 20)
    assert convergence.estimate(data, 20).table().iloc[0]["coefficient"] > -0.1


def test_untraded_exit_day_uses_the_next_trade_within_five_days():
    data = panel.build(market(1, 40))
    data.loc[data.index.isin([21, 22]), "close"] = np.nan
    data.loc[data.index.isin(range(30, 37)), "close"] = np.nan
    future = convergence.add_future(data, 20, ["close"])["future_close"]
    assert future[1] == future[2] == future[3] == data["close"][23]
    assert np.isnan(future[10]) and future[12] == data["close"][37]
    assert future[20:].isna().all()


def test_faster_group_is_detected():
    speeds = np.where(np.arange(160) % 2, 0.06, 0.01)
    built = panel.build(market(160, 400, group=speeds))
    built["fast"] = (built["bond_code"].str[1:].astype(int) % 2).astype(float)
    row = convergence.interaction(convergence.prepare(built, 20), 20, "fast").table().loc["deviation_x"]
    assert row["high"] < 0


def test_correction_by_the_market_price_is_separated_from_the_model():
    data = convergence.prepare(panel.build(market(120, 400)), 20)
    parts = convergence.who_corrects(data, 20)["coefficient"]
    assert parts["log_change"] == pytest.approx(parts["market_change"] - parts["model_change"])
    assert parts["market_change"] < -0.3 and abs(parts["model_change"]) < 0.25


def test_estimation_error_that_fades_is_not_mistaken_for_convergence():
    """市價一直等於真正的價值，偏誤全部來自波動度的估計誤差。誤差消失時看似收斂，固定波動度後就看不到。"""
    data = panel.build(market(60, 200, untraded=0.0))
    true = data["close"]
    noise = pd.Series(np.random.default_rng(3).normal(0, 0.03, len(data)), index=data.index)
    earlier = noise.groupby(data["bond_code"]).shift(20)
    data = data.assign(theoretical_price=true * (1 + noise), fixed_price=true * (1 + earlier))
    data["deviation"] = data["close"] / data["theoretical_price"] - 1
    prepared = convergence.prepare(data, 20)
    assert convergence.estimate(prepared, 20).coefficients[0] < -0.9
    assert abs(convergence.estimate(prepared, 20, outcome="fixed_change").coefficients[0]) < 1e-9


def test_stable_bonds_are_compared_with_bonds_of_similar_deviation():
    data = convergence.prepare(panel.build(market(90, 260, speed=0.05, noise=0.01)), 20)
    # 收斂速度都一樣，只是幅度大的較常被判為穩定
    odds = np.random.default_rng(5).random(len(data))
    data["stable"] = (odds < (data["deviation"].abs() * 8).clip(0.1, 0.9)).astype(float)
    found = convergence.similar_size(data, 20, "stable")
    assert set(found) == {"小", "中", "大"}
    for part in found.values():
        row = part.table().loc["deviation_x"]
        assert row["low"] < 0 < row["high"]


def test_stable_direction_needs_all_nine_scenarios():
    day = date(2027, 1, 29)
    rows = [(code, day, price) for code in "ABCD" for price in range(100, 109)]
    grid = pd.DataFrame([*rows, *[("E", day, p) for p in range(100, 105)]], columns=["bond_code", "trade_date", "theoretical_price"])
    closes = pd.DataFrame({"bond_code": list("ABCDE"), "trade_date": day, "close": [99.0, 109, 104, np.nan, 90]})
    found = convergence.stable_direction(grid, closes)
    assert dict(zip(found["bond_code"], found["stable"], strict=True)) == {"A": 1.0, "B": 1.0, "C": 0.0}


# ---------------------------------------------------------------- 賣回日


def put_market(effect=0.0, **options):
    """前 40 檔各有一個賣回日；賣回日當天起，偏誤多出 effect。"""
    data = market(120, 260, **options)
    calendar = np.sort(data["trade_date"].unique())
    dates = {f"B{i:03}": calendar[80 + 3 * i] for i in range(40)}
    data["next_put_date"] = None
    puts = pd.DataFrame({"bond_code": list(dates), "put_date": list(dates.values())})
    after = data["trade_date"] >= data["bond_code"].map(dates).fillna(date(2099, 1, 1))
    data["close"] *= 1 + effect * after
    return panel.build(data), puts, calendar


@pytest.mark.parametrize("effect", [0.0, 0.05])
def test_change_around_the_put_date_is_measured_against_similar_bonds(effect):
    data, puts, _ = put_market(effect, seed=2, untraded=0.2)
    rows, counts = put_dates.windows(data, puts)
    assert counts["events"] == 40 and 30 <= counts["matched"] <= 40
    found = put_dates.change_around_put(rows, "gap")
    assert list(found) == ["-40 至 -21 日", "-20 至 -1 日", "0 至 20 日", "21 至 40 日", "41 至 60 日"]
    before, after = found["-20 至 -1 日"], found["21 至 40 日"]
    assert before[2] < 0 < before[3]
    assert after[2] < effect < after[3] and (effect == 0 or after[2] > 0)


def test_controls_never_have_a_put_of_their_own_in_the_window():
    data, puts, calendar = put_market(seed=4)
    everyone = pd.DataFrame({"bond_code": sorted(data["bond_code"].unique()), "put_date": calendar[120]})
    rows, counts = put_dates.windows(data, everyone)
    assert rows.empty and counts["events"] == 120 and counts["matched"] == 0


def test_days_to_the_next_put():
    data, _, calendar = put_market(seed=4)
    puts = pd.DataFrame({"bond_code": ["B001", "B001", "B002"], "put_date": [calendar[50], calendar[200], date(2099, 1, 1)]})
    left = put_dates.days_to_put(data, puts)
    mine = left[data["bond_code"] == "B001"].to_numpy()
    assert (mine[0], mine[50], mine[51], mine[200]) == (50, 0, 149, 0) and np.isnan(mine[201])
    assert left[data["bond_code"] == "B002"].isna().all()


# ---------------------------------------------------------------- 分組報酬


def test_cheapest_group_earns_more_when_prices_converge():
    data = panel.build(market(100, 300, speed=0.05, noise=0.01))
    months = portfolio.sort_returns(data, 20)
    table = portfolio.summarize(months)
    assert table["gross_return"][1] > table["gross_return"][5] + 0.02
    assert (table["net_return"] < table["gross_return"]).all()
    assert months["bonds"].eq(20).all() and table["months"].eq(months["trade_date"].nunique()).all()


def test_holding_period_past_the_end_of_the_data_is_left_out():
    data = panel.build(market(10, 120))
    calendar = list(np.sort(data["trade_date"].unique()))
    assert max(calendar.index(day) for day in portfolio.sort_returns(data, 20)["trade_date"]) + 20 < 120


def test_spread_estimate_finds_the_simulated_spread():
    rng = np.random.default_rng(3)
    days, steps, spread = 4000, 200, 0.02
    middle = np.exp(np.cumsum(rng.normal(0, 0.01 / steps**0.5, days * steps))).reshape(days, steps)
    traded = middle * (1 + spread / 2 * rng.choice([-1, 1], middle.shape))
    data = pd.DataFrame({"bond_code": "A", "trade_date": np.arange(days), "close": traded[:, -1], "high": traded.max(1), "low": traded.min(1)})
    # 60 天的估計雜訊很大，用全期平均檢查公式
    squared = portfolio.estimated_spread(data).dropna() ** 2
    assert np.sqrt(squared.mean()) == pytest.approx(spread, rel=0.15)


# ---------------------------------------------------------------- 股債比較


def test_recovers_asymmetric_participation():
    data = market(40, 300)
    stock_return = data.groupby("bond_code")["stock_price"].pct_change().fillna(0)
    follow = np.where(stock_return > 0, 0.7, 0.4) * stock_return
    data["close"] = 100 * (1 + follow).groupby(data["bond_code"]).cumprod()
    both, difference = participation.asymmetry(participation.paired_returns(data))
    assert both.coefficients == pytest.approx([0.7, 0.4], abs=1e-9)
    assert difference["coefficient"] == pytest.approx(0.3, abs=1e-9)


def test_returns_across_an_untraded_day_are_not_paired():
    data = market(1, 30)
    data.loc[10, "close"] = np.nan
    assert len(participation.paired_returns(data)) == 27
    assert len(participation.paired_returns(data, weekly=True)) == 5


def test_participation_is_compared_with_the_model():
    """市價跟著模型走時，和模型的差距是 0；只跟到模型的八成時，看得出來。"""
    data = panel.build(market(40, 300, noise=0.0, speed=0.0))
    value = 100 * data["stock_price"] / 50
    slope = 0.3 / np.cosh(data["stock_price"] / 50 - 1) ** 2
    data["delta"] = slope * (1 + 0 * value)
    same = participation.against_model(participation.paired_returns(data))
    assert same["實際減模型"].coefficients == pytest.approx([0, 0], abs=1e-9)
    assert same["Delta 的倍數"].coefficients == pytest.approx([1, 1], abs=0.06)
    model = data.groupby("bond_code")["theoretical_price"].pct_change().fillna(0)
    data["close"] = 100 * (1 + 0.8 * model).groupby(data["bond_code"]).cumprod()
    less = participation.against_model(participation.paired_returns(data))["實際減模型"].table()
    assert (less["high"] < 0).all()


def test_groups_use_only_what_was_known_before_the_move():
    returns = participation.paired_returns(panel.build(market(20, 80)).assign(delta=0.5))
    parts = participation.groups(returns)
    assert sum(len(parts[name]) for name in ("價外", "價平", "價內")) == len(returns)
    assert (parts["價外"]["start_value"] <= 90).all() and (parts["價內"]["start_value"] >= 110).all()
    assert len(parts["偏誤較低"]) + len(parts["偏誤較高"]) == len(returns)


def test_risk_measures():
    prices = pd.Series([100.0, 110, 99, 120])
    found = participation.risk(prices, prices.pct_change().dropna())
    assert found["累積報酬"] == pytest.approx(0.2) and found["最大回落"] == pytest.approx(0.1)
    assert found["下檔標準差"] == pytest.approx(0.1 / 3**0.5 * 244**0.5)
    table = participation.risk_comparison(panel.build(market(10, 120)))
    assert table["bonds"].eq(10).all()
    assert table.loc["年化波動度：可轉債減股票", "high"] < 0


# ---------------------------------------------------------------- 機器學習


@pytest.fixture(scope="module")
def nonlinear():
    data = panel.build(market(80, 260, seed=5))
    rng = np.random.default_rng(6)
    interaction = np.where(data["moneyness"] > 0, 0.06, -0.06) * (data["debt_ratio"] - 0.5) * 2
    data["deviation"] = interaction - 0.02 * data["put_pressure"] + rng.normal(0, 0.01, len(data))
    return data.dropna(subset=["log_amount"])


FEATURES = [*panel.MODEL_INPUTS, *panel.OTHER_FACTORS]


def test_boosting_beats_the_linear_model_only_when_the_truth_is_nonlinear(nonlinear):
    days = np.sort(nonlinear["trade_date"].unique())
    split = learning.split_by_time(nonlinear, days[120], days[170])
    assert split.train["trade_date"].max() < split.validation["trade_date"].min() <= split.validation["trade_date"].max()
    assert split.validation["trade_date"].max() < split.test["trade_date"].min()
    result = learning.compare(split, FEATURES)
    assert result.scores.loc["LightGBM", "out_of_sample_r2"] > result.scores.loc["線性模型", "out_of_sample_r2"] + 0.2
    assert result.gain_interval[0] > 0

    explained, base = result.boosted.explain(split.test)
    assert base + explained.sum(axis=1).to_numpy() == pytest.approx(result.boosted.predict(split.test))
    assert set(explained.abs().mean().nlargest(2).index) == {"moneyness", "debt_ratio"}

    rng = np.random.default_rng(7)
    simple = nonlinear.assign(deviation=0.05 * nonlinear["debt_ratio"] + rng.normal(0, 0.02, len(nonlinear)))
    result = learning.compare(learning.split_by_time(simple, days[120], days[170]), FEATURES)
    assert result.gain_interval[0] <= 0


def test_memorising_a_bond_does_not_help_with_unseen_issuers(nonlinear):
    """偏誤只由公司決定、和任何變數無關時，沒看過的公司應該預測不出來。"""
    days = np.sort(nonlinear["trade_date"].unique())
    luck = pd.Series(np.random.default_rng(8).normal(0, 0.03, 80), index=np.sort(nonlinear["stock_id"].unique()))
    data = nonlinear.assign(deviation=nonlinear["stock_id"].map(luck))
    seen = learning.compare(learning.split_by_time(data, days[120], days[170]), FEATURES)
    assert seen.scores.loc["LightGBM", "out_of_sample_r2"] > 0.8
    assert learning.unseen_issuers(data, FEATURES, days[150])["out_of_sample_r2"].max() < 0.3


def test_linear_model_handles_missing_and_extreme_values(nonlinear):
    data = nonlinear.copy()
    data.loc[data["bond_code"].isin(["B001", "B002"]), "current_ratio"] = np.nan
    data.iloc[0, data.columns.get_loc("debt_ratio")] = 1e6
    predicted = learning.Linear(FEATURES).fit(data, "deviation").predict(data)
    assert np.isfinite(predicted).all() and np.abs(predicted).max() < 0.5


def test_block_interval_is_wider_when_days_are_correlated():
    rng = np.random.default_rng(9)
    days = np.repeat(np.arange(200), 10)
    shared = np.repeat(np.repeat(rng.normal(size=10), 20), 10)
    alone = rng.normal(size=2000)
    width = [np.diff(learning.block_interval(days, values))[0] for values in (shared, alone)]
    assert width[0] > 5 * width[1]


# ---------------------------------------------------------------- 兩個公式的比較


def two_formulas():
    """兩天、每天 5 檔。第二個公式把價外的債券算得比較低，其他相同。"""
    main = [100.0, 100.0, 100.0, 100.0, 140.0] * 2
    return pd.DataFrame({
        "bond_code": list("ABCDE") * 2, "trade_date": [date(2027, 1, 4)] * 5 + [date(2027, 1, 5)] * 5,
        "main": main, "second": [98.0, 99.0, 100.0, 100.0, 140.0] * 2,
        "conversion_value": [60.0, 89.0, 90.0, 110.0, 140.0] * 2,
        "call_condition_met": [False, None, False, False, True] * 2,
        "close": [99.0, 98.0, 97.0, 104.0, 130.0] + [99.0, 98.0, 97.0, None, 130.0],
    })  # fmt: skip


def test_price_differences_are_reported_by_conversion_value():
    table = agreement.price_differences(two_formulas())
    assert list(table["rows"]) == [10, 4, 4, 2] and list(table["bonds"]) == [5, 2, 2, 1]
    assert list(table["mean"]) == pytest.approx([-0.6, -1.5, 0, 0])
    assert list(table["largest"]) == pytest.approx([2, 2, 0, 0])


def test_deviations_use_the_same_traded_days_for_both_formulas():
    found = agreement.deviations(two_formulas())
    # 已達贖回條件的 E 與沒有成交的 D 不列入
    assert list(found["bond_code"]) == list("ABCDABC")
    assert list(found["second"][:2]) == pytest.approx([99 / 98 - 1, 98 / 99 - 1])
    assert found["difference"].tolist() == pytest.approx((found["second"] - found["main"]).tolist())
    # A 由低估變成高估
    assert agreement.same_direction(found) == pytest.approx(5 / 7)


def test_rank_correlation_is_measured_within_each_day():
    days = np.repeat([date(2027, 1, 4), date(2027, 1, 5), date(2027, 1, 6)], [5, 5, 2])
    main = np.array([1, 2, 3, 4, 5.0] * 2 + [1, 2])
    data = pd.DataFrame({"trade_date": days, "main": main, "second": np.where(days == date(2027, 1, 5), -main, main**3)})
    # 第一天排序相同、第二天完全相反；第三天只有兩檔，不計算
    assert agreement.rank_correlation(data) == (pytest.approx(0), 2)


@pytest.mark.parametrize(("main", "second", "expected"), [
    ((-0.03, -0.04, -0.02), (-0.01, -0.02, -0.001), "方向一致"),
    ((-0.03, -0.04, -0.02), (0.01, 0.005, 0.02), "方向相反"),
    ((-0.03, -0.04, -0.02), (-0.01, -0.02, 0.01), "只有主要公式看得出方向"),
    ((-0.03, -0.07, 0.01), (-0.01, -0.02, -0.001), "只有第二個公式看得出方向"),
    ((-0.03, -0.07, 0.01), (-0.01, -0.02, 0.01), "兩個公式都看不出方向"),
])  # fmt: skip
def test_a_direction_counts_only_when_the_interval_excludes_zero(main, second, expected):
    assert agreement.verdict(main, second) == expected
