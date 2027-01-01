"""補充角度的公式：用封閉解、文獻的數字例子或另一套獨立算法核對。"""

import math
from dataclasses import replace
from datetime import date
from statistics import NormalDist

import pytest

# 只安裝其他資料處理套件的環境會略過這個檔案
pytest.importorskip("numpy")

from cb_angles.company import (  # noqa: E402
    IssuerBond,
    coverage,
    distance_to_default,
    gaps_within_issuer,
    repayments,
    z_score,
)
from cb_angles.dilution import (  # noqa: E402
    diluted_warrant,
    dilution_effect,
    new_shares,
    price_if_unanticipated,
    shares_kept,
    tree_price,
    warrant_from_stock,
)
from cb_angles.implied import implied_credit_spread, implied_volatility, solve_input  # noqa: E402
from cb_angles.repayment import exits, straight_value  # noqa: E402
from cb_pricing import Bond, Call, Market, Put, price_bond  # noqa: E402

cdf = NormalDist().cdf
TYPICAL = Bond(2.6, 50.0, puts=(Put(1.1, 101.0),), call=Call(0.0, 2.49, 100.0, 1.3, 30))


def black_scholes(stock, strike, vol, rate, years):
    d1 = (math.log(stock / strike) + (rate + vol * vol / 2) * years) / (vol * math.sqrt(years))
    return stock * cdf(d1) - strike * math.exp(-rate * years) * cdf(d1 - vol * math.sqrt(years))


# ---- 角度一：市場的預期


def test_implied_volatility_matches_black_scholes():
    # 沒有信用風險、賣回與贖回時，可轉債 = 零息債券 + 2 個買權，和樹無關
    price = 100 * math.exp(-0.015 * 3) + 2 * black_scholes(48, 50, 0.35, 0.015, 3)
    found = implied_volatility(Bond(3.0, 50.0), Market(48, 0.2, 0.015, 0.0), price)
    assert found.status == "found"
    assert found.value == pytest.approx(0.35, abs=0.001)


def test_implied_volatility_does_not_use_the_volatility_passed_in():
    price = price_bond(TYPICAL, Market(48, 0.4, 0.015, 0.02)).price
    found = implied_volatility(TYPICAL, Market(48, 0.9, 0.015, 0.02), price)
    assert found.value == pytest.approx(0.4, abs=0.001)


def test_implied_credit_spread_of_a_bond_that_will_not_convert():
    # 股價只有轉換價的 2%，價值就是 100 × e^(−(r+s)T)
    price = 100 * math.exp(-(0.015 + 0.06) * 2)
    found = implied_credit_spread(Bond(2.0, 50.0), Market(1.0, 0.3, 0.015, 0.0), price)
    assert found.status == "found"
    assert found.value == pytest.approx(0.06, abs=0.0005)


@pytest.mark.parametrize(
    ("solve", "price", "status"),
    [
        (implied_volatility, 90.0, "price_too_low"),
        (implied_volatility, 200.0, "price_too_high"),
        (implied_credit_spread, 125.0, "price_too_high"),
        # 可以立即轉換，理論價不會低於轉換價值 96
        (implied_credit_spread, 90.0, "price_too_low"),
    ],
)
def test_no_solution_is_reported_not_guessed(solve, price, status):
    found = solve(TYPICAL, Market(48, 0.35, 0.015, 0.02), price)
    assert (found.status, found.value) == (status, None)


def test_implied_credit_spread_is_not_reported_when_price_hardly_depends_on_it():
    # 深度價內：利差差 1 個百分點，理論價幾乎不變
    market = Market(95, 0.3, 0.015, 0.02)
    bond = Bond(1.0, 50.0)
    found = implied_credit_spread(bond, market, price_bond(bond, market).price)
    assert (found.status, found.value) == ("insensitive", None)


def test_several_solutions_are_all_reported():
    found = solve_input(lambda x: 100 * (x - 0.5) ** 2, (0.0, 0.25, 0.5, 0.75, 1.0), 4.0)
    assert (found.status, found.value) == ("several", None)
    assert found.candidates == pytest.approx((0.3, 0.7), abs=1e-4)


def test_solution_on_a_grid_point_counts_once():
    found = solve_input(lambda x: 100 * x, (0.0, 0.25, 0.5, 1.0), 25.0)
    assert (found.status, found.value) == ("found", pytest.approx(0.25))


def test_market_price_must_be_positive():
    with pytest.raises(ValueError, match="市價"):
        implied_volatility(TYPICAL, Market(48, 0.35, 0.015, 0.02), 0.0)


# ---- 角度二：等還本的人


def test_return_to_put_and_maturity():
    bond = Bond(3.0, 50.0, puts=(Put(2.0, 101.0),))
    put, maturity = exits(bond, 97.0, risk_free_rate=0.015, recovery=0.4)
    assert (put.kind, put.years, put.amount) == ("put", 2.0, 101.0)
    assert put.total_return == pytest.approx(0.0412371, abs=1e-7)
    assert put.annual_return == pytest.approx(0.0204104, abs=1e-6)
    assert (maturity.kind, maturity.years) == ("maturity", 3.0)
    assert maturity.annual_return == pytest.approx(0.0102048, abs=1e-6)


def test_return_is_not_annualized_within_a_year():
    (put, _) = exits(Bond(3.0, 50.0, puts=(Put(0.25, 101.0),)), 97.0, risk_free_rate=0.015, recovery=0.4)
    assert put.annual_return is None
    assert put.total_return == pytest.approx(0.0412371, abs=1e-7)


def test_break_even_default_probability():
    # 20% 機率只拿回 40 元、80% 機率拿回 101 元，折現後剛好等於市價
    price = math.exp(-0.015 * 2) * (0.8 * 101 + 0.2 * 40)
    (put, _) = exits(Bond(3.0, 50.0, puts=(Put(2.0, 101.0),)), price, risk_free_rate=0.015, recovery=0.4)
    assert put.break_even_default_probability == pytest.approx(0.2)


def test_break_even_default_probability_is_absent_when_price_exceeds_safe_value():
    (maturity,) = exits(Bond(3.0, 50.0), 105.0, risk_free_rate=0.015, recovery=0.4)
    assert maturity.break_even_default_probability is None
    assert maturity.total_return == pytest.approx(-0.047619, abs=1e-6)


def test_exits_refuse_coupon_bonds():
    with pytest.raises(ValueError, match="票息"):
        exits(Bond(2.0, 50.0, coupon=1.0, coupon_times=(1.0, 2.0), coupon_period=1.0), 97.0, risk_free_rate=0.015, recovery=0.4)


def test_straight_value_matches_published_example():
    # Calamos 的例子：5 年期、票息 2%、同公司一般債殖利率 5%（半年複利），面額 1,000 的債券價值 868.72
    times = tuple(k / 2 for k in range(1, 11))
    bond = Bond(5.0, 50.0, coupon=1.0, coupon_times=times, coupon_period=0.5)
    assert straight_value(bond, 2 * math.log(1.025) - 0.01, 0.01) == pytest.approx(86.872, abs=0.001)


def test_straight_value_includes_the_right_to_put():
    bond = Bond(3.0, 50.0, puts=(Put(1.0, 101.0), Put(2.0, 101.0)))
    assert straight_value(bond, 0.015, 0.03) == pytest.approx(101 * math.exp(-0.045))
    # 提早賣回不划算時持有到期
    assert straight_value(Bond(3.0, 50.0, puts=(Put(1.0, 90.0),)), 0.015, 0.03) == pytest.approx(100 * math.exp(-0.135))


def test_straight_value_equals_theoretical_price_when_conversion_is_worthless():
    bond = replace(TYPICAL, call=None)
    assert straight_value(bond, 0.015, 0.03) == pytest.approx(price_bond(bond, Market(0.5, 0.3, 0.015, 0.03)).price, abs=0.01)


# ---- 角度三：公司還不還得起


def test_distance_to_default():
    # 負債面額 F = 10 + 20/2 = 20，V = 100，負債波動度 0.15，資產波動度 0.35
    # DD = (ln 5 + 0.05 − 0.35²/2) ÷ 0.35
    found = distance_to_default(80, 0.4, current_liabilities=10, noncurrent_liabilities=20, past_return=0.05)
    assert found.distance == pytest.approx(4.566251, abs=1e-6)
    assert found.score == pytest.approx(cdf(-4.566251), rel=1e-4)


def test_distance_to_default_without_liabilities_is_undefined():
    with pytest.raises(ValueError, match="負債"):
        distance_to_default(80, 0.4, current_liabilities=0, noncurrent_liabilities=0, past_return=0.05)


def test_z_score():
    found = z_score(
        total_assets=1000, total_liabilities=400, current_assets=300, current_liabilities=200, retained_earnings=50, operating_income=80
    )
    # 6.56×0.1 + 3.26×0.05 + 6.72×0.08 + 1.05×1.5
    assert found.value == pytest.approx(2.9316)
    assert not found.distressed


def test_z_score_below_cutoff_is_distressed():
    found = z_score(
        total_assets=1000, total_liabilities=900, current_assets=200, current_liabilities=300, retained_earnings=-100, operating_income=-20
    )
    # −0.656 − 0.326 − 0.1344 + 1.05×100/900
    assert found.value == pytest.approx(-0.9997333, abs=1e-6)
    assert found.distressed


AS_OF = date(2027, 1, 4)
A = IssuerBond("11111", 500_000_000, date(2029, 6, 1), 100.0, puts=((date(2026, 6, 1), 100.0), (date(2027, 6, 1), 101.0)))
B = IssuerBond("11112", 300_000_000, date(2027, 3, 1), 100.0, conversion_value=130.0)
C = IssuerBond("11113", 200_000_000, date(2030, 3, 1), 100.0)


def test_repayments_count_each_bond_once_at_its_earliest_date():
    found = repayments([A, B, C], AS_OF, until=date(2030, 12, 31))
    assert [(x.bond_code, x.due, x.kind, x.amount) for x in found] == [
        ("11112", date(2027, 3, 1), "maturity", 300_000_000),
        ("11111", date(2027, 6, 1), "put", 505_000_000),
        ("11113", date(2030, 3, 1), "maturity", 200_000_000),
    ]


def test_repayments_flag_bonds_that_would_rather_convert():
    found = {x.bond_code: x.likely_converted for x in repayments([A, B], AS_OF, until=date(2027, 12, 31))}
    # 不知道轉換價值時不判斷
    assert found == {"11111": None, "11112": True}


@pytest.mark.parametrize("bond", [replace(A, puts=((date(2027, 6, 1), None),)), replace(B, redemption=None)])
def test_repayments_need_the_amount_to_be_known(bond):
    with pytest.raises(ValueError, match="還本價格"):
        repayments([bond], AS_OF, until=date(2027, 12, 31))


def test_repayments_ignore_bonds_due_later():
    assert repayments([replace(C, redemption=None)], AS_OF, until=date(2027, 12, 31)) == []


def test_coverage():
    due = repayments([A, B, C], AS_OF, until=date(2027, 12, 31))
    found = coverage(due, current_assets=1_610_000_000, current_liabilities=1_000_000_000)
    assert found.total == 805_000_000
    # 轉換價值高於還本金額的 11112 扣掉後
    assert found.excluding_likely_converted == 505_000_000
    assert found.share_of_current_assets == pytest.approx(0.5)
    assert found.exceeds_working_capital


def test_gaps_within_issuer_use_the_other_bonds_average():
    spreads = {"11111": 0.05, "11112": 0.02, "11113": 0.03, "22221": 0.09}
    found = gaps_within_issuer(spreads, {code: code[:4] for code in spreads})
    assert found == pytest.approx({"11111": 0.025, "11112": -0.02, "11113": -0.005})


# ---- 角度四：轉換後的股本稀釋


def test_new_shares_and_shares_kept():
    shares = new_shares([(500_000_000, 50.0), (300_000_000, 30.0)])
    assert shares == 20_000_000
    assert shares_kept(80_000_000, shares) == pytest.approx(0.8)


def test_diluted_warrant_matches_textbook_example():
    # Brealey–Myers 的 United Glue：每股公司價值 12.5、履約價 10、4 年、σ 0.41、年利率 10%，
    # 認股權證股數是原股數的 1/10，價值 6.04
    found = diluted_warrant(12.5, 10.0, 0.41, math.log(1.1), 4.0, ratio=0.1)
    assert found == pytest.approx(6.04, abs=0.01)


def test_warrant_from_stock_recovers_firm_value():
    rate, ratio = math.log(1.1), 0.1
    warrant = diluted_warrant(12.5, 10.0, 0.41, rate, 4.0, ratio=ratio)
    stock = 12.5 - ratio * warrant
    d1 = (math.log(1.25) + (rate + 0.41**2 / 2) * 4) / 0.82
    stock_volatility = 0.41 * (12.5 / stock) * (1 - ratio / (1 + ratio) * cdf(d1))
    assert warrant_from_stock(stock, 10.0, stock_volatility, rate, 4.0, ratio=ratio) == pytest.approx(warrant, abs=1e-6)


def test_dilution_hardly_matters_once_it_is_in_the_stock_price():
    # Schulz–Trautmann（1994）與 Sidenius（1996）：用觀察到的股價與股價波動度時，不必再調整
    with_dilution = warrant_from_stock(48, 50, 0.35, 0.015, 3.0, ratio=0.15)
    assert with_dilution == pytest.approx(black_scholes(48, 50, 0.35, 0.015, 3.0), rel=0.01)


def held_to_maturity(stock, kept, years, vol=0.35, rate=0.015):
    """沒有信用風險、只能在到期日轉換時的封閉解：零息債券加上 2 × kept 個買權。"""
    return 100 * math.exp(-rate * years) + 2 * kept * black_scholes(stock, 50, vol, rate, years)


@pytest.mark.parametrize("stock", [35, 48, 70])
def test_unanticipated_dilution_matches_closed_form(stock):
    expected = held_to_maturity(stock, 0.85, 3.0) - held_to_maturity(stock, 1.0, 3.0)
    bond = Bond(3.0, 50.0, conversion_start=3.0)
    assert dilution_effect(bond, Market(stock, 0.35, 0.015, 0.0), 0.85) == pytest.approx(expected, abs=0.01)


@pytest.mark.parametrize("stock", [35, 48, 60])
def test_unanticipated_dilution_with_put_matches_numerical_integration(stock):
    # 賣回日當天的價值有封閉解，對那天的股價積分就是現在的價值，和樹無關
    def value(kept, nodes=4000):
        total = 0.0
        for k in range(nodes):
            z = -8 + 16 * (k + 0.5) / nodes
            later = stock * math.exp((0.015 - 0.35**2 / 2) * 1.0 + 0.35 * z)
            total += max(103.0, held_to_maturity(later, kept, 1.5)) * math.exp(-z * z / 2)
        return total * 16 / nodes / math.sqrt(2 * math.pi) * math.exp(-0.015)

    bond = Bond(2.5, 50.0, puts=(Put(1.0, 103.0),), conversion_start=2.5)
    found = dilution_effect(bond, Market(stock, 0.35, 0.015, 0.0), 0.85)
    assert found == pytest.approx(value(0.85) - value(1.0), abs=0.01)


@pytest.mark.parametrize("stock", [35, 48, 58])
def test_dilution_tree_without_dilution_matches_main_model(stock):
    # 用來算差額的樹，在沒有稀釋時要和主要模型一致，包括賣回、贖回與信用利差。
    # 二元樹的節點沒有對齊贖回門檻，所以容許 0.25 元；算差額時大多互相抵銷
    bond = Bond(2.5, 50.0, puts=(Put(1.0, 101.0),), call=Call(0.5, 2.4, 100.0, 1.3, 1), conversion_start=0.25)
    market = Market(stock, 0.35, 0.015, 0.03)
    assert tree_price(bond, market, 1.0) == pytest.approx(price_bond(bond, market).price, abs=0.25)


def test_dilution_when_converting_now():
    # 股價已達贖回門檻時價值就是轉換價值：140 變成 15 + 0.85 × 140
    bond = Bond(2.5, 50.0, call=Call(0.0, 2.4, 100.0, 1.3, 1))
    assert dilution_effect(bond, Market(70, 0.35, 0.015, 0.02), 0.85) == pytest.approx(-6.0)


def test_price_if_unanticipated_adds_the_effect_to_the_theoretical_price():
    market = Market(48, 0.35, 0.015, 0.02)
    expected = price_bond(TYPICAL, market).price + dilution_effect(TYPICAL, market, 0.85)
    assert price_if_unanticipated(TYPICAL, market, 0.85) == pytest.approx(expected)


def test_dilution_refuses_coupon_bonds():
    with pytest.raises(ValueError, match="票息"):
        dilution_effect(Bond(2.0, 50.0, coupon=1.0, coupon_times=(1.0, 2.0), coupon_period=1.0), Market(48, 0.35, 0.015, 0.02), 0.85)


def test_no_new_shares_means_no_dilution():
    market = Market(48, 0.35, 0.015, 0.02)
    assert price_if_unanticipated(TYPICAL, market, 1.0) == pytest.approx(price_bond(TYPICAL, market).price)


def test_shares_kept_must_be_a_share():
    with pytest.raises(ValueError, match="股數"):
        shares_kept(0, 100)
