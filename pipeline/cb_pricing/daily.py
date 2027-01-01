"""由契約條款與歷史股價，算出某一檔可轉債某一天的理論價與定價偏誤。

只使用評價日以前（含當日）的資料，輸出欄位對應資料表 core.valuation。
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date

from .contracts import Bond, Call, DefaultModel, Market, Put
from .estimates import historical_volatility
from .tree import price_bond, price_curve

VOLATILITY_DAYS = 120
# 有收盤價的比例低於這個值就不估波動度
MIN_COVERAGE = 0.8


@dataclass(frozen=True)
class StockDay:
    """一個交易日的未還原收盤價；無成交為 None。"""

    date: date
    close: float | None
    adjustment_factor: float = 1.0


@dataclass(frozen=True)
class CallTerm:
    start: date
    end: date
    trigger_ratio: float
    trigger_days: int
    price: float = 100.0


@dataclass(frozen=True)
class Terms:
    """零票息可轉債的條款。conversion_prices 是（生效日, 轉換價）。"""

    maturity: date
    conversion_prices: tuple[tuple[date, float], ...]
    conversion_start: date
    conversion_end: date | None = None
    puts: tuple[tuple[date, float], ...] = ()
    call: CallTerm | None = None
    redemption: float = 100.0

    def conversion_price_on(self, day: date) -> float:
        effective = [item for item in self.conversion_prices if item[0] <= day]
        if not effective:
            raise ValueError("評價日沒有已生效的轉換價")
        return max(effective)[1]


@dataclass(frozen=True)
class DayValue:
    trade_date: date
    theoretical_price: float
    delta: float
    stock_price: float
    conversion_price: float
    volatility: float
    volatility_standard_error: float
    credit_spread: float
    risk_free_rate: float
    # 贖回門檻已連續達標的天數（含當日）
    days_met: int
    bond: Bond
    market: Market


def consecutive_days_met(terms: Terms, history: Sequence[StockDay]) -> int:
    """從最後一天往回數。沒有收盤價的日子視為中斷。"""
    call, count = terms.call, 0
    for day in reversed(history):
        if count == call.trigger_days or not call.start <= day.date <= call.end or day.close is None:
            break
        if day.close < call.trigger_ratio * terms.conversion_price_on(day.date) * (1 - 1e-9):
            break
        count += 1
    return count


def value_day(
    terms: Terms,
    history: Sequence[StockDay],
    as_of: date,
    *,
    risk_free_rate: float,
    credit_spread: float,
    volatility_days: int = VOLATILITY_DAYS,
    volatility_lag: int = 0,
    model: DefaultModel | None = None,
) -> DayValue:
    """計算 as_of 當天的理論價。資料不足以評價時丟出 ValueError，並說明原因。

    history 依日期排序，每個交易日一筆。volatility_lag 大於 0 時，改用那麼多個交易日之前估計的波動度，
    其他輸入仍是當天的；用來檢查偏誤縮小是不是只因為波動度的估計期間移動。
    """
    if as_of >= terms.maturity:
        raise ValueError("評價日已到期")
    if any(a.date >= b.date for a, b in itertools.pairwise(history)):
        raise ValueError("股價歷史的日期必須由舊到新，且每天只有一筆")
    past = [d for d in history if d.date <= as_of]
    if not past or past[-1].date != as_of or past[-1].close is None:
        raise ValueError("評價日沒有股票收盤價")
    last = max(0, len(past) - volatility_lag)
    window = [None if d.close is None else d.close * d.adjustment_factor for d in past[max(0, last - volatility_days - 1) : last]]
    if len(window) <= volatility_days or sum(c is not None for c in window) < MIN_COVERAGE * len(window):
        raise ValueError("股價歷史不足，無法估計波動度")
    volatility = historical_volatility(window)

    def years(day: date) -> float:
        return (day - as_of).days / 365

    call = None
    days_met = 0
    if terms.call and terms.call.end >= as_of:
        days_met = consecutive_days_met(terms, past)
        call = Call(
            max(0.0, years(terms.call.start)),
            years(terms.call.end),
            terms.call.price,
            terms.call.trigger_ratio,
            terms.call.trigger_days,
            days_met,
        )
    conversion_price = terms.conversion_price_on(as_of)
    bond = Bond(
        maturity=years(terms.maturity),
        conversion_price=conversion_price,
        redemption=terms.redemption,
        puts=tuple(Put(years(day), price) for day, price in terms.puts if as_of <= day <= terms.maturity),
        call=call,
        conversion_start=max(0.0, years(terms.conversion_start)),
        conversion_end=None if terms.conversion_end is None else years(terms.conversion_end),
    )
    market = Market(past[-1].close, volatility.value, risk_free_rate, credit_spread)
    value = price_bond(bond, market, model=model)
    return DayValue(
        trade_date=as_of,
        theoretical_price=value.price,
        delta=value.delta,
        stock_price=market.stock_price,
        conversion_price=conversion_price,
        volatility=volatility.value,
        volatility_standard_error=volatility.standard_error,
        credit_spread=credit_spread,
        risk_free_rate=risk_free_rate,
        days_met=days_met,
        bond=bond,
        market=market,
    )


def deviation(market_price: float | None, theoretical_price: float) -> float | None:
    """定價偏誤（市價 − 理論價）÷ 理論價。無成交時沒有市價，回傳 None。"""
    return None if market_price is None else (market_price - theoretical_price) / theoretical_price


def scenarios(
    value: DayValue,
    stock_changes: Sequence[float],
    volatility_changes: Sequence[float],
    credit_spread_changes: Sequence[float],
    *,
    model: DefaultModel | None = None,
) -> dict[tuple[float, float, float], float]:
    """情境理論價，鍵是（股價變動比率, 波動度增減, 信用利差增減），對應 core.valuation_scenario。

    信用利差調降後最低為 0，鍵仍是原本的增減；否則利差低於 1 個百分點的債券（多半是有擔保的）湊不滿 9 種組合，
    就永遠不會被判定穩定或不穩定。波動度調整後小於等於 0 的組合不回傳。
    """
    market = value.market
    stocks = [market.stock_price * (1 + change) for change in stock_changes]
    result = {}
    for dv in volatility_changes:
        for ds in credit_spread_changes:
            volatility, spread = market.volatility + dv, max(0.0, round(market.credit_spread + ds, 12))
            if volatility <= 0:
                continue
            shifted = replace(market, volatility=volatility, credit_spread=spread)
            curve = price_curve(value.bond, shifted, stocks, model=model)
            result |= {(change, dv, ds): v.price for change, v in zip(stock_changes, curve, strict=True)}
    return result
