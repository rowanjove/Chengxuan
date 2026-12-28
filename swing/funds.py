from datetime import date
from copy import deepcopy
from math import isfinite
from .rules import D, money


def premium(price, ref, day, cfg):
    if (
        not ref
        or ref.get("asof", "")[:10] != day
        or ref.get("currency") != "CNY"
        or not ref.get("verified")
        or ref.get("holiday")
        or not isinstance(ref.get("value"), (float, int))
        or not isfinite(ref["value"])
        or ref["value"] <= 0
        or ref.get("seen")
        and ref["asof"] > ref["seen"]
        or not ("14:55" <= ref["asof"][11:16] <= "15:00")
        or ref.get("basis") not in ("IOPV", "已披露净值", "自估值")
    ):
        return None, "参考值缺失、错时或海外休市，不能据价格回撤低吸"
    p = D(price) / D(ref["value"]) - 1
    return float(p), (
        "高溢价禁止新增"
        if p >= D(cfg["premium_block"])
        else "溢价警示"
        if p >= D(cfg["premium_warn"])
        else ""
    )


def schedule(day, clock, terms, side="buy"):
    days = sorted(set(terms["days"]) - set(terms.get("closed", [])))
    dates = [d for d in days if d > day or (d == day and clock < terms["cutoff"])]
    lags = terms[side]
    if (
        not dates
        or len(lags) != 3
        or not all(type(n) is int for n in lags)
        or len(dates) <= max(lags)
        or sorted(lags) != lags
        or min(lags) < 0
    ):
        raise ValueError("缺有效开放日或结算日")
    if not terms["start"] <= dates[0] <= terms["end"]:
        raise ValueError("条款不在有效期")
    result = dict(
        zip(
            ["apply", "nav", "confirm", "available"],
            [dates[0]] + [dates[n] for n in lags],
            strict=True,
        )
    )
    if terms.get("settlement_days"):
        days = [
            d for d in sorted(set(terms["settlement_days"])) if d >= result["confirm"]
        ]
        shift = lags[2] - lags[1]
        if len(days) <= shift:
            raise ValueError("缺到账日历")
        result["available"] = days[shift]
    return result


def check_terms(t, amount, used=0):
    if not t or not all(
        t.get(k)
        for k in (
            "channel",
            "class",
            "scope",
            "tiers",
            "days",
            "buy",
            "sell",
            "verified",
        )
    ):
        return "渠道费表或开放日未核实"
    if not all(
        k in t
        for k in ("offset", "count_to", "start", "end", "minimum", "cutoff", "buy_rate")
    ):
        return "渠道计费信息不完整"
    if (
        t["count_to"] not in ("confirm", "apply", "nav")
        or t["tiers"][0][0] != 0
        or sorted(t["tiers"]) != t["tiers"]
        or len({r[0] for r in t["tiers"]}) != len(t["tiers"])
        or any(type(n) is not int or not 0 <= fee <= 1 for n, fee in t["tiers"])
        or not 0 <= t["buy_rate"] <= 1
    ):
        return "赎回计日或费率未核"
    if t.get("status") != "开放" or t.get("quota") is None:
        return "暂停或额度未知"
    if amount < t["minimum"]:
        return "低于申购起点"
    if D(amount) + D(used) > D(t["quota"]):
        return "合并额度不足"
    return ""


def redeem_rate(terms, start, end):
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days + terms["offset"]
    tiers = terms["tiers"]
    if not tiers or tiers[0][0] != 0 or sorted(tiers) != tiers or days < 0:
        raise ValueError("费率阶梯不全")
    return D(max((v for v in tiers if days >= v[0]), key=lambda v: v[0])[1])


class OTC:
    """使用与场内相同的现金容器，申请先冻结，定价只在净值到达后发生。"""

    def __init__(self, book):
        self.book = book
        self.orders = []
        self.lots = []
        self.used = {}

    def apply(self, u, t, day, clock, amount, lot=None):
        side = "sell" if lot is not None else "buy"
        dates = schedule(day, clock, t, side)
        key = (t["scope"], dates["apply"])
        amt = D(amount)
        if amt <= 0:
            raise ValueError("数量无效")
        if side == "buy":
            err = check_terms(t, amount, self.used.get(key, 0) + D(t.get("used", 0)))
            if err:
                raise ValueError(err)
            if self.book.cash < amt:
                raise ValueError("可用现金不足")
            self.book.cash -= amt
            self.used[key] = self.used.get(key, 0) + amt
        else:
            if (
                not t.get("redeem")
                or not t.get("verified")
                or not any(lot is position for position in self.lots)
                or lot["uid"] != u
                or lot["available"] > dates["apply"]
                or lot["qty"] < amt
            ):
                raise ValueError("不可赎回")
            lot["qty"] -= amt
        order = dict(
            **dates,
            uid=u,
            side=side,
            amount=amt,
            lot=lot,
            terms=deepcopy(t),
            state="冻结",
        )
        self.orders.append(order)
        return order

    def settle(self, today, values):
        for o in self.orders:
            t = o["terms"]
            u = o["uid"]
            day = o["nav"]
            amt = o["amount"]
            if o["state"] == "冻结" and day <= today and (u, day) in values:
                nav = D(values[u, day])
                if nav <= 0:
                    raise ValueError("无效净值")
                if o["side"] == "buy":
                    fee = money(amt - amt / (1 + D(t["buy_rate"])))
                    o.update(qty=money((amt - fee) / nav), fee=fee)
                else:
                    fee = money(
                        amt
                        * nav
                        * redeem_rate(t, o["lot"]["confirm"], o[t["count_to"]])
                    )
                    o.update(proceeds=money(amt * nav) - fee, fee=fee)
                o["state"] = "已定价"
            if o["state"] == "已定价" and today >= o["confirm"]:
                if o["side"] == "buy":
                    self.lots.append(
                        dict(
                            uid=u,
                            qty=o["qty"],
                            available=o["available"],
                            confirm=o["confirm"],
                        )
                    )
                o["state"] = "已确认"
            if o["state"] == "已确认" and today >= o["available"]:
                if o["side"] == "sell":
                    self.book.cash += o["proceeds"]
                o["state"] = "已结算"
