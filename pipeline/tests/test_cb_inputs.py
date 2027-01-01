"""門檻與題目在 benchmarks/input_standards.py。"""

import argparse
import math
from dataclasses import replace
from datetime import timedelta

import pytest

pytest.importorskip("numpy")

from benchmarks.input_standards import LIMITS, evaluate, example  # noqa: E402
from cb_pricing import DefaultModel  # noqa: E402
from cb_pricing.daily import StockDay, scenarios, value_day  # noqa: E402
from cb_pricing.estimates import historical_volatility  # noqa: E402
from formula import PROVISIONAL, add_options, chosen, parameters  # noqa: E402


@pytest.fixture(scope="module")
def result():
    return evaluate()


# 速度依機器而定，不放進自動測試
@pytest.mark.parametrize("standard", [k for k in LIMITS if k != "scenario_seconds"])
def test_standard(result, standard):
    assert result[standard] <= LIMITS[standard], result["mistake_details"]


TERMS, HISTORY = example()
TODAY = HISTORY[160].date


def value(terms=TERMS, history=HISTORY, credit_spread=0.02, **kwargs):
    return value_day(terms, history, TODAY, risk_free_rate=0.015, credit_spread=credit_spread, **kwargs)


def test_bond_that_can_no_longer_be_converted_is_a_straight_bond():
    ended = replace(TERMS, conversion_end=TODAY - timedelta(days=1), puts=())
    years = (TERMS.maturity - TODAY).days / 365
    assert value(ended).theoretical_price == pytest.approx(100 * math.exp(-0.035 * years), abs=0.005)


def test_waiting_to_convert_is_worth_no_more_than_converting_now():
    waiting = replace(TERMS, conversion_start=TODAY + timedelta(days=60))
    assert value(waiting).theoretical_price <= value().theoretical_price + 0.01


@pytest.mark.parametrize("history", [HISTORY[:161] + [HISTORY[160]], [HISTORY[1], HISTORY[0], *HISTORY[2:161]]])
def test_history_must_have_one_row_per_day_in_order(history):
    with pytest.raises(ValueError, match="日期"):
        value(history=history)


def test_scenarios_match_direct_valuation_and_skip_impossible_inputs():
    base = value()
    grid = scenarios(base, (0.0, 0.2), (-1.0, 0.0), (-0.03, 0.0, 0.01))
    assert set(grid) == {(ds, 0.0, dc) for ds in (0.0, 0.2) for dc in (-0.03, 0.0, 0.01)}
    assert grid[0.0, 0.0, 0.0] == pytest.approx(base.theoretical_price)


def test_low_spread_bonds_still_get_all_nine_scenarios():
    """利差低於 1 個百分點時調降到 0 為止，否則有擔保的債券永遠不能判定偏誤是否穩定。"""
    base = value(credit_spread=0.004)
    grid = scenarios(base, (0.0,), (-0.05, 0.0, 0.05), (-0.01, 0.0, 0.01))
    assert len(grid) == 9
    assert grid[0.0, 0.0, -0.01] == pytest.approx(value(credit_spread=0.0).theoretical_price)


def test_short_term_volatility_window_uses_only_the_latest_days():
    # 前 100 天幾乎不動，最後 60 天明顯波動
    closes = [50 + 0.01 * (i % 2) if i < 101 else 50 + 2 * (i % 2) for i in range(161)]
    history = [StockDay(d.date, c) for d, c in zip(HISTORY, closes, strict=False)]
    assert value(history=history, volatility_days=60).volatility > 1.2 * value(history=history).volatility


def test_earlier_volatility_changes_nothing_but_the_volatility():
    lagged, early = value(volatility_days=60, volatility_lag=20), HISTORY[:141]
    expected = value_day(TERMS, early, early[-1].date, risk_free_rate=0.015, credit_spread=0.02, volatility_days=60).volatility
    assert lagged.volatility == expected
    now = value(volatility_days=60)
    assert (lagged.stock_price, lagged.conversion_price, lagged.days_met) == (now.stock_price, now.conversion_price, now.days_met)
    with pytest.raises(ValueError, match="股價歷史不足"):
        value(volatility_days=150, volatility_lag=20)


def test_large_move_beyond_the_price_limit_counts_as_that_days_return():
    # 沒有漲跌幅限制時的大跌不是漲跌停，不併入下一天
    calm = [100.0, 101.0] * 5
    assert historical_volatility([*calm, 60.0, 60.5]).returns == 11
    assert historical_volatility([*calm, 111.0, 112.0]).returns == 10


# ---------------------------------------------------------------- 選擇公式


def choose(*arguments):
    parser = argparse.ArgumentParser()
    add_options(parser)
    return chosen(parser, parser.parse_args(arguments))


def test_main_formula_is_the_default_and_its_recorded_name_has_not_changed():
    """已經存進資料庫的主要公式結果靠這個名稱辨認，改了就會找不到。"""
    assert choose() is None and choose("--model", "tf") is None
    assert parameters(None) == {"model": "Tsiveriotis-Fernandes"}


def test_second_formula_records_its_two_settings():
    assert choose("--model", "ayache") == PROVISIONAL
    model = choose("--model", "ayache", "--recovery", "0", "--stock-drop", "1")
    assert model == DefaultModel(0.0, 1.0)
    assert parameters(model) == {"model": "Ayache-Forsyth-Vetzal", "recovery": 0.0, "stock_drop": 1.0}


@pytest.mark.parametrize("arguments", [("--recovery", "0.4"), ("--model", "ayache", "--recovery", "1"), ("--model", "ayache", "--stock-drop", "-0.1")])
def test_settings_that_would_be_ignored_or_are_impossible_are_refused(arguments):
    with pytest.raises(SystemExit):
        choose(*arguments)


def test_the_two_formulas_agree_when_there_is_no_credit_risk():
    found = value(credit_spread=0.0, model=DefaultModel(0.4, 0.3)).theoretical_price
    assert found == pytest.approx(value(credit_spread=0.0).theoretical_price, abs=0.01)
