from collections import defaultdict
from datetime import date
import csv
import json
from math import isfinite
from .store import read, put
from .rules import D, money
from .data import valid_bar


def account(db, cut, wm=None):
    cash = D(0)
    clearing = []
    arrivals = []

    def settle(day):
        nonlocal cash
        for available, amount in arrivals:
            if available <= day:
                cash += amount
        arrivals[:] = [(a, v) for a, v in arrivals if a > day]
        clearing[:] = [(a, v) for a, v in clearing if a > day]

    meta = {r["uid"]: r for r in read(db, "meta", cut, wm=wm)}
    terms = defaultdict(list)
    for r in read(db, "rule", cut, wm=wm):
        terms[r["uid"]].append(r)
    lots = defaultdict(list)
    plans = {}
    known = False
    for row in read(db, "ledger", cut, wm=wm):
        settle(row["day"])
        op = row["op"]
        u = row["uid"]
        kind = meta.get(u, {}).get("kind", "otc" if u.startswith("of") else "unknown")
        q = D(row.get("qty", 0))
        v = money(row.get("amount", 0))
        p = D(row.get("price", 0))
        cost = money(row.get("fee", 0))
        if min(q, v, p, cost) < 0:
            raise ValueError("流水不能为负")
        if op == "deposit":
            cash += v
            known = True
        elif op == "withdraw":
            if v > cash - sum(a for _, a in clearing):
                raise ValueError("可取现金不足")
            cash -= v
        elif op == "transit":
            if not row.get("available"):
                raise ValueError("缺到账日")
            if row["available"] < row["day"]:
                raise ValueError("到账日早于流水")
            arrivals.append((row["available"], v))
        elif op == "plan":
            plans[row["tag"]] = row
        elif op == "cancel":
            plans.pop(row["target"], None)
        elif op in ("buy", "holding", "sell"):
            if q <= 0 or p <= 0:
                raise ValueError("成交或批次缺数值")
            if op == "sell":
                left = q
                for lot in lots[u]:
                    if lot.get("sellable", "9999") > row["day"]:
                        continue
                    used = min(left, lot["qty"])
                    left -= used
                    lot["qty"] -= used
                if left:
                    raise ValueError("卖出超过可卖份额")
                proceeds = money(p * q) - cost
                if proceeds < 0 or row.get("available", "9999") < row["day"]:
                    raise ValueError("卖出金额或到账日错误")
                if kind == "otc":
                    if not row.get("available"):
                        raise ValueError("场外赎回缺到账日")
                    arrivals.append((row["available"], proceeds))
                else:
                    cash += proceeds
                    clearing.append((row.get("available", "9999"), proceeds))
            else:
                if op == "buy":
                    rule = next(
                        (
                            r
                            for r in reversed(terms[u])
                            if r["day"] <= row["day"] <= r.get("end", "")
                        ),
                        None,
                    )
                    same_day = (
                        kind == "etf"
                        and rule
                        and rule.get("verified")
                        and rule.get("values", {}).get("tplus") == 0
                    )
                    if row.get("sellable", "") < row["day"] or (
                        row.get("sellable") == row["day"] and not same_day
                    ):
                        raise ValueError("买入可卖日违反结算规则")
                    cash -= money(p * q) + cost
                lots[u].append(dict(row, qty=q, price=p))
        elif op == "dividend":
            cash += v
        else:
            raise ValueError("未知流水类型")
        if cash < 0:
            raise ValueError("流水余额不足，请核对期初现金和顺序")
    settle(cut[:10])
    locked = sum((a for _, a in clearing), D(0))
    pending = sum((a for _, a in arrivals), D(0))
    return dict(
        known=known,
        cash=cash,
        withdrawable=max(D(0), cash - locked),
        pending=pending,
        lots={
            u: [lot for lot in ls if lot["qty"]]
            for u, ls in lots.items()
            if any(lot["qty"] for lot in ls)
        },
        plans=list(plans.values()),
    )


def ingest(db, path):
    count = 0
    with db, path.open("r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            if "op" in r:
                data = {
                    k: v for k, v in r.items() if v and k not in ["uid", "day", "id"]
                }
                for k in ["available", "sellable", "expires"]:
                    if k in data:
                        date.fromisoformat(data[k])
                if data["op"] in ("buy", "holding") and not data.get("sellable"):
                    raise ValueError("缺可卖日期")
                count += put(
                    db, "ledger", r["uid"], r["day"], data, "手工", tag=r["id"]
                )
            else:
                k = r["kind"]
                data = json.loads(r["json"])
                if k not in [
                    "meta",
                    "bar",
                    "trade",
                    "action",
                    "factor",
                    "event",
                    "review",
                    "reference",
                    "limit",
                    "terms",
                    "rule",
                    "calendar",
                    "lookthrough",
                    "benchmark",
                    "checked",
                ]:
                    raise ValueError("未知补录类别")
                if k == "bar":
                    valid_bar(data, "open" not in data)
                if k == "trade":
                    if (
                        data.get("verified") is not True
                        or r.get("tag")
                        or data.get("status") not in ("正常", "ST", "退市整理")
                        or type(data.get("halt")) is not bool
                    ):
                        raise ValueError("交易状态须逐日核验，tag 留空")
                    for field in ("close", "ref", "up", "down"):
                        if field in ("up", "down") and not {"up", "down"}.intersection(
                            data
                        ):
                            continue
                        x = data.get(field)
                        if type(x) not in (int, float) or not isfinite(x) or x <= 0:
                            raise ValueError("需有效收盘、参考价和成对限价")
                    if "up" in data and not data["down"] <= data["close"] <= data["up"]:
                        raise ValueError("当日收盘超出限价")
                if k == "action":
                    values = [data["ratio"], data["cash"], data.get("price_cash", 0)]
                    if (
                        any(
                            type(x) not in (float, int) or not isfinite(x) or x < 0
                            for x in values
                        )
                        or not values[0]
                    ):
                        raise ValueError("权益无效")
                    if "verified" in data and type(data["verified"]) is not bool:
                        raise ValueError("核验字段须为布尔值")
                    if "pay" in data and date.fromisoformat(
                        data["pay"]
                    ) < date.fromisoformat(r["day"]):
                        raise ValueError("到账早于除权")
                    if r.get("tag"):
                        raise ValueError("同一证券同日权益必须合并为一行并留空 tag")
                if k == "meta" and data["kind"] not in ["stock", "etf", "otc"]:
                    raise ValueError("品种超范围")
                if not r["source"]:
                    raise ValueError("缺来源")
                count += put(
                    db,
                    k,
                    r["uid"],
                    r["day"],
                    data,
                    r["source"],
                    published=r.get("published", ""),
                    tag=r.get("tag", ""),
                )
        account(db, "9999-12-31T23:59:59")
    return count
