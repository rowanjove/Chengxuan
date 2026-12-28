"""核验模拟持仓与自选股票权益的派息日，不将现金流写入实盘。"""

import json
import time
import re
import socket
from .status import rows
from .store import connect, ROOT, config, now, read, put


def collect(db, folder):
    import baostock as bs

    jobs = set()
    for f in sorted(folder.glob("*/results.json")):
        r = json.loads(f.read_text("utf8"))
        jobs.update(
            (e["uid"], e["day"][:4])
            for name in ("双轨", "宽基与公告")
            if name in r["results"]
            for e in r["results"][name]["orders"]
            if e["side"] in ("权益", "核对")
        )
    cfg = config()
    actions = {(r["uid"], r["day"]): r for r in read(db, "action", now())}
    jobs.update(
        (u, d[:4])
        for u, d in actions
        if u in cfg["watch"] and d >= cfg["history_start"]
    )
    done = {
        (r["uid"], r["day"][:4])
        for r in read(db, "paydate_check", now())
        if r["seen"][:10] == now()[:10]
    }
    socket.setdefaulttimeout(25)
    if bs.login().error_code != "0":
        raise ValueError("连接失败")
    try:
        for u, y in sorted(jobs - done):
            if not re.fullmatch("(sh|sz)[0-9]{6}", u):
                continue
            code = u[:2] + "." + u[2:]
            data = list(rows(bs.query_dividend_data(code, year=y, yearType="operate")))
            with db:
                for item in data:
                    d = item["dividOperateDate"]
                    if item["code"] != code or not d or (u, d) not in actions:
                        continue
                    raw = float(item["dividCashPsBeforeTax"] or 0)
                    pay = item["dividPayDate"]
                    matched = (
                        abs(raw - actions[u, d]["cash"]) < 0.00001
                        and len(pay) == 10
                        and pay >= d
                    )
                    put(
                        db,
                        "paydate",
                        u,
                        d,
                        dict(
                            pay=pay,
                            matched=matched,
                            cash=raw,
                            stock_day=item["dividStockMarketDate"],
                            registered=item["dividRegistDate"],
                        ),
                        "BaoStock 实施分红",
                    )
                put(
                    db,
                    "paydate_check",
                    u,
                    y + "-01-01",
                    dict(entries=len(data)),
                    "BaoStock 实施分红",
                )
            print(u, y, len(data), flush=True)
            time.sleep(0.2)
    finally:
        bs.logout()


if __name__ == "__main__":
    db = connect(ROOT / "local/live.sqlite")
    try:
        collect(db, ROOT / "output/live/market")
    finally:
        db.close()
