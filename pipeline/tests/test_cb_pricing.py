"""門檻與題目在 benchmarks/standards.py。這裡只負責讓每一項都成為自動測試。"""

from dataclasses import replace

import pytest

# 只安裝其他資料處理套件的環境會略過這個檔案
pytest.importorskip("numpy")

from benchmarks.standards import LIMITS, evaluate  # noqa: E402
from cb_pricing import Bond, Call, Market, Put, price_bond  # noqa: E402

BOND = Bond(3.0, 50.0)
MARKET = Market(50.0, 0.3, 0.015, 0.02)


@pytest.fixture(scope="module")
def result():
    return evaluate()


# 速度依機器而定，不放進自動測試
@pytest.mark.parametrize("standard", [k for k in LIMITS if k != "milliseconds"])
def test_standard(result, standard):
    assert result[standard] <= LIMITS[standard], result["violation_details"]


@pytest.mark.parametrize(
    ("bond", "market"),
    [
        (replace(BOND, maturity=0.0), MARKET),
        (replace(BOND, conversion_price=-1.0), MARKET),
        (BOND, replace(MARKET, volatility=0.0)),
        (BOND, replace(MARKET, stock_price=float("nan"))),
        (BOND, replace(MARKET, credit_spread=-0.01)),
        (replace(BOND, puts=(Put(3.5, 101.0),)), MARKET),
        (replace(BOND, coupon=1.0, coupon_times=(1.0,)), MARKET),
        (replace(BOND, call=Call(0, 2, consecutive_days=30, days_met=31)), MARKET),
        # 股價低於門檻，不可能已連續達標
        (replace(BOND, call=Call(0, 2, consecutive_days=30, days_met=5)), MARKET),
        (replace(BOND, call=Call(2, 1)), MARKET),
        (replace(BOND, call=Call(0, 3.5)), MARKET),
        (replace(BOND, call=Call(0, 2, trigger_ratio=0.0)), MARKET),
    ],
)
def test_bad_input_is_rejected(bond, market):
    with pytest.raises(ValueError):
        price_bond(bond, market)


def test_bond_already_past_its_call_trigger_is_worth_its_conversion_value():
    bond = replace(BOND, call=Call(0, 2.9, consecutive_days=30, days_met=30))
    value = price_bond(bond, replace(MARKET, stock_price=70.0))
    assert value.price == pytest.approx(140.0)
    assert value.delta == 1.0


def test_put_on_the_valuation_date_sets_the_floor():
    value = price_bond(replace(BOND, puts=(Put(0.0, 101.0),)), replace(MARKET, stock_price=20.0))
    assert (value.price, value.delta) == (101.0, 0.0)


def test_more_days_already_met_means_an_earlier_call_and_a_lower_price():
    prices = [
        price_bond(
            replace(BOND, call=Call(0, 2.9, consecutive_days=30, days_met=d)), replace(MARKET, stock_price=66.0)
        ).price
        for d in (0, 10, 20, 29)
    ]
    assert prices == sorted(prices, reverse=True)


def test_delta_matches_repricing_near_the_call_trigger():
    bond = replace(BOND, call=Call(0, 2.9, consecutive_days=30))
    for stock in (45.0, 60.0, 64.0):
        up, down = (price_bond(bond, replace(MARKET, stock_price=stock + e)).price for e in (0.25, -0.25))
        # 轉換價值是股價的 2 倍
        assert price_bond(bond, replace(MARKET, stock_price=stock)).delta == pytest.approx((up - down) / 1.0, abs=0.01)
