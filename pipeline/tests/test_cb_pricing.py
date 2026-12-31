"""門檻與題目在 benchmarks/standards.py。這裡只負責讓每一項都成為自動測試。"""

from dataclasses import replace

import pytest
from benchmarks.standards import LIMITS, evaluate
from cb_pricing import Bond, Call, Market, Put, price_bond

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
    ],
)
def test_bad_input_is_rejected(bond, market):
    with pytest.raises(ValueError):
        price_bond(bond, market)
