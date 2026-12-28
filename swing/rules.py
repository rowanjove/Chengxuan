from decimal import Decimal, ROUND_HALF_UP
from math import isfinite


def D(x):
    return Decimal(str(x))


def money(x):
    return D(x).quantize(D(".01"), rounding=ROUND_HALF_UP)


def rule(m, day, status="正常", age=99, override=None):
    b = m["board"]
    stock = m["kind"] == "stock"
    first, step = (
        (200, 1) if b == "科创板" else ((100, 1) if b == "北交所" else (100, 100))
    )
    pct = {"科创板": 0.20, "创业板": 0.20, "北交所": 0.30}.get(b, 0.10)
    old_gem = b == "创业板" and day < "2020-08-24"
    if old_gem:
        pct = 0.05 if "ST" in status else 0.10
    if (
        b == "创业板"
        and m.get("uid") in {"sz300216", "sz300156", "sz300090"}
        and day >= "2020-08-24"
    ):
        pct = 0.10
    if b in ["沪主板", "深主板"] and "ST" in status and day < "2026-07-06":
        pct = 0.05
    if stock and (
        age <= 1
        if b == "北交所"
        else age <= 5
        and (b == "科创板" or (b == "创业板" and not old_gem) or day >= "2023-04-10")
    ):
        pct = None
    base = dict(
        first=first,
        step=step,
        tick=0.01 if stock else 0.001,
        pct=pct,
        tplus=1,
        maximum={"科创板": 100000, "创业板": 300000}.get(b, 1000000),
    )
    base.update(override or {})
    if stock:
        base["tplus"] = 1
    if (
        any(
            type(base[k]) is not int or base[k] < 1
            for k in ("first", "step", "maximum")
        )
        or base["tplus"] not in (0, 1)
        or not 0 < base["tick"] <= 1
        or (base["pct"] is not None and not 0 < base["pct"] < 1)
    ):
        raise ValueError("交易规则参数无效")
    return base


def tick(x, r):
    unit = D(r["tick"])
    return (D(x) / unit).quantize(D(1), rounding=ROUND_HALF_UP) * unit


def limits(bar, r):
    ref = D(bar.get("ref", 0))
    if not ref.is_finite() or ref < 0:
        raise ValueError("无效参考价")
    pct = r["pct"]
    up, down = (
        (tick(ref * (1 + D(pct)), r), tick(ref * (1 - D(pct)), r))
        if pct and ref
        else (None, None)
    )
    if up and up == ref:
        up += D(r["tick"])
    if down and down == ref:
        down -= D(r["tick"])
    supplied = [
        k for k in ("up", "down") if bar.get(k) is not None and not D(bar[k]).is_nan()
    ]
    if supplied:
        if (
            len(supplied) != 2
            or not all(
                D(bar[k]).is_finite() and D(bar[k]) == tick(bar[k], r) for k in supplied
            )
            or not 0 < D(bar["down"]) < D(bar["up"])
        ):
            raise ValueError("涨跌停价不完整或无效")
        if up and (
            abs(up - D(bar["up"])) > D(r["tick"])
            or abs(down - D(bar["down"])) > D(r["tick"])
        ):
            raise ValueError("涨跌停价冲突")
        return D(bar["up"]), D(bar["down"])
    return up, down


def units(q, r):
    return (
        0
        if q < r["first"]
        else int(r["first"] + ((q - r["first"]) // r["step"]) * r["step"])
    )


def fees(m, side, price, q, day, cfg):
    value = D(price) * D(q)
    stock = m["kind"] == "stock"
    k = "stock" if stock else "fund"
    commission = (
        money(max(D(cfg[k + "_min"]), value * D(cfg[k + "_rate"]))) if q else D(0)
    )
    transfer = (
        money(
            value
            * D(0.00001 if day >= "2022-04-29" or m["board"] == "北交所" else 0.00002)
        )
        if stock and not cfg["included_transfer"]
        else D(0)
    )
    if (
        stock
        and m["board"] == "沪主板"
        and cfg.get("early_sh")
        and q
        and day < "2012-01-01"
        and not cfg["included_transfer"]
    ):
        transfer = money(max(D(1), D(q) * D(".001")))
    stamp = (
        money(value * D(0.0005 if day >= "2023-08-28" else 0.001))
        if stock and side == "sell"
        else D(0)
    )
    return (commission + transfer + stamp) * D(cfg.get("cost_mult", 1))


def price_at_open(bar, r, side, cfg):
    if (
        not bar.get("volume")
        or not isfinite(bar["volume"])
        or bar["volume"] <= 0
        or bar.get("halt") in (1, True)
    ):
        return None, "停牌或无量"
    up, down = limits(bar, r)
    if r["pct"] and not up:
        return None, "缺涨跌停参考"
    if (
        not all(
            isfinite(bar.get(k, 0)) and bar.get(k, 0) > 0
            for k in ("low", "open", "high")
        )
        or not bar["low"] <= bar["open"] <= bar["high"]
    ):
        return None, "开盘行情无效"
    buy = side == "buy"
    op = D(bar["open"])
    if up and not down <= op <= up:
        return None, "开盘价超出限价，待核对特殊规则"
    if (buy and up and op >= up) or (not buy and down and op <= down):
        return None, ("一字" if bar["high"] == bar["low"] else "开盘触及") + (
            "涨停" if buy else "跌停"
        )
    delta = (D(cfg["slippage"]) + D(cfg["half_spread"])) * D(cfg.get("cost_mult", 1))
    p = tick(op * (1 + delta if buy else 1 - delta), r)
    p = max(D(bar["low"]), min(p, D(bar["high"])))
    if up:
        p = max(down, min(p, up))
    return p, ""


def size(m, r, price, stop, cash, equity, budget, liquidity, day, cfg, risk_left=None):
    if not 0 < stop < price:
        return 0, 0, 0
    risk = min(
        equity * cfg["risk"],
        equity * cfg["total_risk"] if risk_left is None else risk_left,
    )
    cap = cfg["stock_cap"] if m["kind"] == "stock" else cfg["etf_cap"]
    amount = min(cash, budget, cap * equity, liquidity * cfg["participation"])
    q = units(int(min(amount / price, risk / (price - stop), r["maximum"])), r)
    best = (0, 0, 0)
    left, right = 0, (q - r["first"]) // r["step"]
    while left <= right:
        mid = (left + right) // 2
        q = r["first"] + mid * r["step"]
        cost = fees(m, "buy", price, q, day, cfg)
        both = cost + fees(m, "sell", stop, q, day, cfg)
        loss = money(
            (D(price) - D(stop)) * q
            + both
            + D(price)
            * q
            * 2
            * (D(cfg["slippage"]) + D(cfg["half_spread"]))
            * D(cfg.get("cost_mult", 1))
        )
        if D(price) * q + cost <= D(amount) and loss <= D(risk):
            best = q, float(both), float(loss)
            left = mid + 1
        else:
            right = mid - 1
    return best
