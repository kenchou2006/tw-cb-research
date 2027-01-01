"""等還本的人：持有到賣回日或到期日的報酬、市價容許的違約機率，和純債券價值。"""

from __future__ import annotations

import math
from dataclasses import dataclass

from cb_pricing import Bond
from cb_pricing.tree import accrued


@dataclass(frozen=True)
class Exit:
    kind: str  # put 或 maturity
    years: float
    amount: float
    total_return: float
    # 不足一年時不年化，和網站的規則相同
    annual_return: float | None
    # 違約機率高於這個數字時，持有到這一天的期望報酬就低於無風險利率。
    # 市價已高於無風險現值時為 None，代表光靠還本一定不划算
    break_even_default_probability: float | None


def exits(bond: Bond, price: float, *, risk_free_rate: float, recovery: float) -> tuple[Exit, ...]:
    """以市價買進，持有到每個賣回日與到期日的結果。recovery 是違約時拿回面額的比例。"""
    if bond.coupon:
        raise ValueError("尚不支援有票息的債券")
    if not price > 0:
        raise ValueError("市價必須大於 0")
    if not 0 <= recovery < 1:
        raise ValueError("回收率必須在 0 以上、1 以下（不含 1）")
    dates = [("put", p.time, p.price) for p in sorted(bond.puts, key=lambda p: p.time) if p.time > 0]
    found = []
    for kind, years, amount in [*dates, ("maturity", bond.maturity, bond.redemption)]:
        # 市價 × e^(rT) = (1 − q) × 還本金額 + q × 回收金額
        needed, recovered = price * math.exp(risk_free_rate * years), recovery * bond.face
        probability = (amount - needed) / (amount - recovered)
        found.append(Exit(
            kind, years, amount,
            total_return=amount / price - 1,
            annual_return=(amount / price) ** (1 / years) - 1 if years >= 1 else None,
            break_even_default_probability=min(probability, 1.0) if probability >= 0 else None,
        ))  # fmt: skip
    return tuple(found)


def straight_value(bond: Bond, risk_free_rate: float, credit_spread: float) -> float:
    """拿掉轉換權、只留賣回權的價值。現金流以無風險利率加信用利差折現，和理論價的債券部分一致。

    沒有計入發行人贖回權：轉換權沒有價值時，股價通常離贖回門檻很遠。
    """
    payments = {bond.maturity: bond.redemption}
    for t in bond.coupon_times if bond.coupon else ():
        payments[t] = payments.get(t, 0.0) + bond.coupon
    puts = {p.time: p.price + accrued(bond, p.time) for p in bond.puts}
    value, later = 0.0, bond.maturity
    for t in sorted({0.0, *payments, *puts}, reverse=True):
        value = value * math.exp(-(risk_free_rate + credit_spread) * (later - t))
        # 先決定是否賣回，再付當天票息，順序和理論價的樹相同
        value = max(value, puts.get(t, 0.0)) + (payments.get(t, 0.0))
        later = t
    return value
