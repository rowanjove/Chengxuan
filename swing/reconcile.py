"""复查本机模拟组合下单与在仓期间的交易状态和权益。只向公开源查询代码与日期。"""

from collections import defaultdict
import sys
import re
import json
import time
import socket
from pathlib import Path
from .store import ROOT, connect, put, now, read
from .status import rows


def intervals(events):
    grouped = defaultdict(list)
    for e in events:
        if e["side"] in ("buy", "sell") and re.fullmatch("(sh|sz)[0-9]{6}", e["uid"]):
            grouped[e["uid"]].append(e)
    for u, orders in grouped.items():
        start = None
        for e in orders:
            if not start:
                start = e["signal"]
            if (
                e["side"] == "sell"
                and e["left"] == 0
                or e["side"] == "buy"
                and not e["qty"]
            ):
                yield u, start, e["day"]
                start = None
        if start:
            yield u, start, orders[-1]["day"]


def check(events, db):
    import baostock as bs

    old = socket.getdefaulttimeout()
    socket.setdefaulttimeout(25)
    done = {(x["uid"], x["day"]) for x in read(db, "trade", now())}
    jobs = sorted(set(intervals(events)), key=lambda x: x[1], reverse=True)
    failures = 0
    try:
        if bs.login().error_code != "0":
            raise ValueError("连接失败")
        for i, (u, start, end) in enumerate(jobs):
            if (u, start) in done and (u, end) in done:
                continue
            code = u[:2] + "." + u[2:]
            for retry in range(2):
                try:
                    recs = list(
                        rows(
                            bs.query_history_k_data_plus(
                                code,
                                "date,code,close,preclose,tradestatus,isST,adjustflag",
                                start_date=start,
                                end_date=end,
                                adjustflag="3",
                            )
                        )
                    )
                    if not recs:
                        raise ValueError("空状态")
                    with db:
                        for r in recs:
                            if (
                                r["code"] != code
                                or r["adjustflag"] != "3"
                                or not start <= r["date"] <= end
                            ):
                                raise ValueError("代码或日期不一致")
                            if r["isST"] not in ("0", "1") or r["tradestatus"] not in (
                                "0",
                                "1",
                            ):
                                continue
                            if r["tradestatus"] == "1" and (
                                not r["close"] or not r["preclose"]
                            ):
                                continue
                            put(
                                db,
                                "trade",
                                u,
                                r["date"],
                                dict(
                                    ref=float(r["preclose"] or 0),
                                    close=float(r["close"] or 0),
                                    halt=r["tradestatus"] == "0",
                                    status="ST" if r["isST"] == "1" else "正常",
                                ),
                                "BaoStock 不复权",
                            )
                    failures = 0
                    if i % 25 == 0:
                        print(i, len(jobs), u, len(recs), flush=True)
                    break
                except Exception as exc:
                    if not retry:
                        time.sleep(2)
                        bs.logout()
                        if bs.login().error_code != "0":
                            raise ValueError("重连失败")
                    else:
                        print(u, type(exc).__name__, flush=True)
                        failures += 1
                        if failures >= 4:
                            raise
            time.sleep(0.15)
    finally:
        bs.logout()
        socket.setdefaulttimeout(old)


def dividends(events, db):
    import akshare as ak

    for u in sorted(
        {
            e["uid"]
            for e in events
            if e["side"] == "核对" and re.fullmatch("(sh|sz|bj)[0-9]{6}", e["uid"])
        }
    ):
        try:
            data = ak.stock_history_dividend_detail(symbol=u[2:]).to_dict("records")
            with db:
                for a in data:
                    d = str(a["除权除息日"])[:10]
                    if a["进度"] == "实施" and len(d) == 10:
                        put(
                            db,
                            "action",
                            u,
                            d,
                            dict(
                                cash=float(a["派息"]) / 10,
                                ratio=1 + (float(a["送股"]) + float(a["转增"])) / 10,
                                announced=str(a["公告日期"]),
                            ),
                            "新浪分红·每10股换算",
                        )
            print(u, len(data), flush=True)
        except Exception as exc:
            print(u, type(exc).__name__, flush=True)
        time.sleep(0.6)


if __name__ == "__main__":
    file = Path(sys.argv[1]).resolve()
    if not file.is_relative_to((ROOT / "output/live/market").resolve()):
        raise ValueError("仅核对本机模拟组合")
    variant = sys.argv[3] if len(sys.argv) > 3 else "双轨"
    events = json.loads(file.read_text("utf8"))["results"][variant]["orders"]
    db = connect(ROOT / "local/live.sqlite")
    try:
        if sys.argv[2] == "status":
            check(events, db)
        elif sys.argv[2] == "actions":
            dividends(events, db)
        else:
            raise ValueError("请输入 status 或 actions")
    finally:
        db.close()
