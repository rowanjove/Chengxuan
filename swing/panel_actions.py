"""按固定队列与年份取实施数据。独立于个人持仓和成交结果。"""

import math
import socket
import time
from datetime import date
from .panel import cohort
from .status import rows
from .store import ROOT, connect, read, put, now


def parse(r, u, year):
    day = r["dividOperateDate"]
    if not day:
        return None
    if r["code"] != u[:2] + "." + u[2:] or date.fromisoformat(day).year != year:
        raise ValueError("权益证券或年份不符")
    cash, stock, bonus = [
        float(r[k] or 0)
        for k in ("dividCashPsBeforeTax", "dividStocksPs", "dividReserveToStockPs")
    ]
    if not math.isfinite(cash + stock + bonus) or min(cash, stock, bonus) < 0:
        raise ValueError("权益字段异常")
    pay = r["dividPayDate"]
    if pay and date.fromisoformat(pay) < date.fromisoformat(day):
        raise ValueError("错误派息日")
    return day, dict(
        cash=cash,
        ratio=1 + stock + bonus,
        pay=pay,
        stock_day=r["dividStockMarketDate"],
        announced=r["dividPlanDate"],
        description=r["dividCashStock"],
    )


def collect(db):
    import baostock as bs

    ids = cohort(read(db, "listing", now()))
    known = {(r["uid"], int(r["day"][:4])) for r in read(db, "panel_div_check", now())}
    jobs = [
        (u, y) for u in sorted(ids) for y in range(2019, 2022) if (u, y) not in known
    ]
    if not jobs:
        return
    socket.setdefaulttimeout(12)
    if bs.login().error_code != "0":
        raise ValueError("无会话")
    fails = 0
    try:
        for i, (u, y) in enumerate(jobs):
            try:
                data = [
                    parse(r, u, y)
                    for r in rows(
                        bs.query_dividend_data(
                            u[:2] + "." + u[2:], year=y, yearType="operate"
                        )
                    )
                ]
                with db:
                    seen = {}
                    for entry in data:
                        if not entry:
                            continue
                        day, action = entry
                        if day in seen:
                            if seen[day] == action:
                                continue
                            if (
                                (seen[day]["cash"] == 0 or action["cash"] == 0)
                                and dict(action, cash=0) == dict(seen[day], cash=0)
                                and action["description"].startswith("10派0.5元")
                                and max(action["cash"], seen[day]["cash"]) == 0.05
                            ):
                                action = dict(action, cash=0.05)
                            elif (
                                u == "sz300034"
                                and day == "2020-07-07"
                                and {seen[day]["cash"], action["cash"]}
                                == {0.12, 0.119817}
                            ):
                                action = dict(
                                    min((seen[day], action), key=lambda x: x["cash"]),
                                    cash=0.1198169,
                                )
                                action["basis"] = (
                                    "https://static.cninfo.com.cn/finalpage/2021-04-23/1209769852.PDF#page=31"
                                )
                            else:
                                raise ValueError("同日多项权益")
                        seen[day] = action
                    for day, action in seen.items():
                        put(db, "panel_div", u, day, action, "BaoStock 分红实施")
                    put(
                        db,
                        "panel_div_check",
                        u,
                        f"{y}-01-01",
                        dict(count=len(seen)),
                        "BaoStock 分红实施",
                    )
                if i % 25 == 0:
                    print(i, len(jobs), u, flush=True)
                fails = 0
            except Exception as exc:
                print(u, y, type(exc).__name__, str(exc)[:60], flush=True)
                fails += 1
                if fails >= 3:
                    raise
                bs.logout()
                time.sleep(2)
                if bs.login().error_code != "0":
                    raise ValueError("重连失败")
            time.sleep(0.22)
    finally:
        bs.logout()


if __name__ == "__main__":
    db = connect(ROOT / "local/live.sqlite")
    try:
        collect(db)
    finally:
        db.close()
