import numpy as np
import pytest

from cb_pricing import price_bond
from price_model.contracts import COLUMNS, LIMITS, outside_range, sample_contract, to_bond
from price_model.evaluate import broken_rules, error_summary
from price_model.features import european, features
from price_model.make_data import generate, load_data
from price_model.model import PriceModel
from price_model.price_one import parse_row, price_one


def row(**changes):
    base = dict(
        conversion_value=95.0, volatility=0.35, risk_free_rate=0.015, credit_spread=0.02, maturity=2.5,
        redemption=100.0, put_time=1.0, put_price=101.0, lock=0.0, days_met=0.0,
    )  # fmt: skip
    return np.array([(base | changes)[name] for name in COLUMNS])


@pytest.fixture(scope="module")
def data():
    return generate(contracts=60, seed=1, workers=2)


@pytest.fixture(scope="module")
def trained(data):
    return PriceModel("quadratic").fit(data["rows"], data["prices"], data["groups"])


def test_training_contracts_stay_in_the_stated_ranges():
    rng = np.random.default_rng(0)
    for _ in range(300):
        rows = sample_contract(rng)
        assert not outside_range(rows).any()
        for r in rows:
            to_bond(r)


def test_consecutive_days_only_counted_above_the_trigger():
    rng = np.random.default_rng(0)
    rows = np.concatenate([sample_contract(rng) for _ in range(300)])
    value, days = rows[:, COLUMNS.index("conversion_value")], rows[:, COLUMNS.index("days_met")]
    assert (days[value < 130] == 0).all()
    assert (days[value >= 130] > 0).any()


def test_answers_are_the_formula_price(data):
    for i in (0, 333, 700):
        assert data["prices"][i] == pytest.approx(price_bond(*to_bond(data["rows"][i])).price, abs=0.03)


def test_same_seed_gives_same_data_whatever_the_number_of_workers(data):
    again = generate(contracts=60, seed=1, workers=1)
    assert np.array_equal(again["prices"], data["prices"])
    assert not np.array_equal(generate(contracts=60, seed=2, workers=2)["prices"], data["prices"])


def test_european_hint_matches_the_formula_when_only_maturity_counts():
    # 到期才能轉換，且沒有賣回與贖回，和 benchmarks.standards 的解析解是同一個案例
    from benchmarks.standards import european as reference
    from cb_pricing import Bond, Market

    expected, _ = reference(Bond(3.0, 100.0, redemption=102.0, conversion_start=3.0), Market(90.0, 0.4, 0.015, 0.03))
    assert european(90.0, 102.0, 3.0, 0.4, 0.015, 0.03) == pytest.approx(expected, abs=1e-9)


def test_features_are_finite_at_the_edges():
    rows = np.array([row(put_time=0, put_price=0), row(conversion_value=130, days_met=29), row(maturity=LIMITS["maturity"][0])])
    assert np.isfinite(features(rows)[0]).all()


@pytest.mark.parametrize("kind", ["quadratic", "boosting", "network"])
def test_each_kind_learns_and_survives_saving(kind, data, tmp_path):
    model = PriceModel(kind, rounds=0.3).fit(data["rows"], data["prices"], data["groups"])
    predicted = model.predict(data["rows"])
    assert np.abs(predicted - data["prices"]).mean() < 0.1 * data["prices"].std()
    model.save(tmp_path / "model.joblib")
    assert np.array_equal(PriceModel.load(tmp_path / "model.joblib").predict(data["rows"]), predicted)


def test_price_never_below_conversion_value_while_convertible(trained, data):
    rows = data["rows"]
    convertible = rows[:, COLUMNS.index("lock")] == 0
    predicted = trained.predict(rows)
    assert (predicted[convertible] >= rows[convertible, 0]).all()


def test_contract_already_callable_is_worth_its_conversion_value(trained):
    assert trained.predict(np.array([row(conversion_value=150.0, days_met=30)]))[0] == 150.0


def test_outside_range_names_the_offending_column():
    flags = outside_range(np.array([row(), row(volatility=1.5), row(maturity=8.0)]))
    assert [[COLUMNS[j] for j in np.nonzero(f)[0]] for f in flags] == [[], ["volatility"], ["maturity"]]


def test_price_one_falls_back_to_the_formula_outside_the_range(trained):
    inside, outside = price_one(trained, row()), price_one(trained, row(volatility=1.5))
    assert inside["usable"] and inside["problems"] == []
    assert not outside["usable"] and outside["problems"] == ["volatility"]
    assert outside["formula"] == pytest.approx(price_bond(*to_bond(row(volatility=1.5))).price)


def test_command_line_reads_percentages_and_stock_price():
    parsed = parse_row(
        "--stock 47.5 --conversion-price 50 --volatility 35 --rate 1.5 --spread 2 --years 2.5 "
        "--put-years 1 --put-price 101".split()
    )
    assert parsed == pytest.approx(row())


def test_error_summary_is_in_price_units():
    summary = error_summary(np.array([100.0, 100.0, 100.0, 104.0]), np.array([100.0, 100.0, 99.0, 100.0]))
    assert summary["mean"] == pytest.approx(1.25)
    assert summary["bias"] == pytest.approx(1.25)
    assert summary["worst"] == pytest.approx(4.0)


def test_broken_rules_catches_a_model_that_ignores_credit_spread():
    rows = np.array([row(), row(conversion_value=60.0)])
    spread = COLUMNS.index("credit_spread")
    assert broken_rules(lambda r: 100 + r[:, 0] / 10 - 50 * r[:, spread], rows) == {"股價上漲 2%，價格下跌": 0, "利差增加 1 個百分點，價格上升": 0}
    assert broken_rules(lambda r: 100 - r[:, 0] / 10 + 50 * r[:, spread], rows) == {"股價上漲 2%，價格下跌": 2, "利差增加 1 個百分點，價格上升": 2}


def test_changing_the_ranges_requires_new_data_and_training(trained, data, tmp_path, monkeypatch):
    np.savez(tmp_path / "train.npz", **data)
    trained.save(tmp_path / "model.joblib")
    assert len(load_data(tmp_path / "train.npz")["prices"]) == len(data["prices"])
    monkeypatch.setitem(LIMITS, "volatility", (0.15, 1.2))
    with pytest.raises(SystemExit, match="make_data"):
        load_data(tmp_path / "train.npz")
    with pytest.raises(SystemExit, match="train"):
        PriceModel.load(tmp_path / "model.joblib")


def test_missing_files_say_which_command_to_run_first(tmp_path):
    with pytest.raises(SystemExit, match="make_data"):
        load_data(tmp_path / "train.npz")
    with pytest.raises(SystemExit, match="train"):
        PriceModel.load(tmp_path / "model.joblib")
