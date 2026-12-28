"""开盘条件仅用于研究，实际成交另计滑点、涨跌停和费用。"""

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR


def band(close, stop, stock):
    if not (close and stop and 0 < stop < close):
        return None
    unit = Decimal("0.01" if stock else "0.001")
    top = Decimal(str(close))
    lo = ((top + Decimal(str(stop))) / 2).quantize(unit, rounding=ROUND_CEILING)
    hi = top.quantize(unit, rounding=ROUND_FLOOR)
    if lo <= hi and lo > Decimal(str(stop)):
        return float(lo), float(hi)
    return None


def outside(order, opening):
    if "band" not in order:
        return False
    pair = order["band"]
    return not pair or not pair[0] <= opening <= pair[1]
