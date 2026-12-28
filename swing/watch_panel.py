"""上交所2012 年起历史迁移检验批次。公开状态与权益按证券年度续采，不改历史版本。"""

from hashlib import sha256
import re
import socket
import time

from .panel import compact
from .panel_actions import parse
from .status import rows
from .store import ROOT, connect, now, read, put

START = "2010-01-01"
BEGIN = "2012-01-01"
END = "2015-12-31"
FUNDS = ("sh510050", "sh510180", "sh510880")


def cohort(listings, begin=BEGIN, salt="chengxuan08:"):
    pool = {
        r["uid"]
        for r in listings
        if r["type"] == "1"
        and re.fullmatch(r"sh60[0-9]{4}", r["uid"])
        and r["ipoDate"]
        and r["ipoDate"] < begin
        and (not r["outDate"] or r["outDate"] >= begin)
    }
    ids = sorted(pool, key=lambda u: sha256((salt + u).encode()).digest())
    return {u: "沪主板" for u in ids[:100]}


def collect(db, *, start=START, begin=BEGIN, end=END, salt="chengxuan08:", subset=None):
    import baostock as bs

    ids = cohort(read(db, "listing", now()), begin, salt) if subset is None else subset
    if len(ids) != 100:
        raise ValueError("缺少沪市历史上市名册")
    done = {(r["uid"], r["day"]) for r in read(db, "panel_div_check", now())}
    covered = {
        r[0]
        for r in db.execute(
            "select uid from facts where kind='status_history' and day=? and json_extract(payload,'$.end')=?",
            (start, end),
        )
    }
    jobs = [(u, None) for u in ids if u not in covered] + [
        (u, y)
        for u in ids
        for y in range(int(begin[:4]), int(end[:4]) + 1)
        if (u, str(y) + "-01-01") not in done
    ]
    print("待采集", len(jobs), flush=True)
    if not jobs:
        return
    socket.setdefaulttimeout(15)
    if bs.login().error_code != "0":
        raise ValueError("无法连接 BaoStock")
    fails = 0
    try:
        for i, (u, y) in enumerate(jobs):
            code = "sh." + u[2:]
            try:
                with db:
                    if not y:
                        data = compact(
                            rows(
                                bs.query_history_k_data_plus(
                                    code,
                                    "date,code,preclose,close,tradestatus,isST,adjustflag",
                                    start_date=start,
                                    end_date=end,
                                    adjustflag="3",
                                )
                            ),
                            u,
                            start,
                            end,
                        )
                        put(
                            db,
                            "status_history",
                            u,
                            start,
                            dict(end=end, values=data),
                            "BaoStock 历史状态 · 原价",
                        )
                    else:
                        acts = {}
                        for r in rows(
                            bs.query_dividend_data(code, year=y, yearType="operate")
                        ):
                            pair = parse(r, u, y)
                            if not pair:
                                continue
                            d, a = pair
                            if d in acts and acts[d] != a:
                                raise ValueError("同日权益冲突，待核")
                            acts[d] = a
                        for d, a in acts.items():
                            put(db, "panel_div", u, d, a, "BaoStock 分红实施")
                        put(
                            db,
                            "panel_div_check",
                            u,
                            f"{y}-01-01",
                            dict(count=len(acts)),
                            "BaoStock 分红实施",
                        )
                if i % 20 == 0:
                    print(i, u, y, flush=True)
                fails = 0
            except Exception as e:
                print("失败", u, y, type(e).__name__, str(e)[:70], flush=True)
                fails += 1
                if fails >= 3:
                    raise
                bs.logout()
                time.sleep(2)
                if bs.login().error_code != "0":
                    raise
            time.sleep(0.28)
    finally:
        bs.logout()


if __name__ == "__main__":
    from .sh_payout import collect as payouts

    db = connect(ROOT / "local/live.sqlite")
    try:
        collect(db)
        payouts(db, ("2012", "2013", "2014", "2015"), FUNDS)
    finally:
        db.close()
