"""沪深 2022 至 2026 历史状态，独立缓存。缺失、异常不推定为正常。"""

import argparse
import hashlib
import re
import socket
import time
from contextlib import closing
from .store import ROOT, connect, put, read, now
from .panel import compact
from .status import rows

START = "2022-01-01"
END = "2026-12-25"
SOURCE = "BaoStock 历史状态 · 原价"


def universe(listings):
    return {
        r["uid"]
        for r in listings
        if r["type"] == "1"
        and re.fullmatch(r"(sh60|sh688|sz00|sz30)[0-9]+", r["uid"])
        and len(r["uid"]) == 8
        and r["ipoDate"]
        and r["ipoDate"] <= END
        and (not r["outDate"] or r["outDate"] >= START)
    }


def cached(db):
    return {
        r[0]
        for r in db.execute(
            """SELECT uid FROM facts WHERE kind='status_history' AND day=?
           AND source=? AND json_extract(payload,'$.end')=?
           AND json_array_length(payload,'$.values')>0""",
            (START, SOURCE, END),
        )
    }


def merge(db, stage, ids):
    pending = sorted(ids & cached(stage) - cached(db))
    with db:
        for u in pending:
            block = next(
                b
                for b in read(stage, "status_history", now(), u)
                if b["day"] == START and b["end"] == END and b["source"] == SOURCE
            )
            put(
                db,
                "status_history",
                u,
                START,
                dict(end=END, values=block["values"]),
                SOURCE,
            )
    return len(pending)


def collect(stage, jobs):
    import baostock as bs

    if not jobs:
        return
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(30)
    try:
        if bs.login().error_code != "0":
            raise ValueError("BaoStock 连接失败")
        failures = 0
        for i, u in enumerate(jobs, 1):
            try:
                data = compact(
                    rows(
                        bs.query_history_k_data_plus(
                            u[:2] + "." + u[2:],
                            "date,code,preclose,close,tradestatus,isST,adjustflag",
                            start_date=START,
                            end_date=END,
                            adjustflag="3",
                        )
                    ),
                    u,
                    START,
                    END,
                )
                with stage:
                    put(
                        stage,
                        "status_history",
                        u,
                        START,
                        dict(end=END, values=data),
                        SOURCE,
                    )
                if i == 1 or i % 25 == 0 or i == len(jobs):
                    print(now(), i, len(jobs), u, len(data), flush=True)
                failures = 0
            except Exception as exc:
                failures += 1
                print(now(), u, type(exc).__name__, str(exc)[:60], flush=True)
                if failures >= 3:
                    raise
                bs.logout()
                time.sleep(3)
                if bs.login().error_code != "0":
                    raise ValueError("重连失败")
            time.sleep(0.35)
    finally:
        socket.setdefaulttimeout(previous)
        bs.logout()


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--merge", action="store_true")
    mode.add_argument("--summary", action="store_true")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("limit 应为正数")
    with (
        closing(connect(ROOT / "local/live.sqlite")) as db,
        closing(connect(ROOT / "local/market-status.sqlite")) as stage,
    ):
        ids = universe(read(db, "listing", now()))
        if not ids:
            raise ValueError("请先取得历史名册")
        if args.merge:
            print("已合并", merge(db, stage, ids))
        live = ids & cached(db)
        pending = ids - live - cached(stage)
        print(
            "应采",
            len(ids),
            "实库",
            len(live),
            "待合并",
            len(ids - live - pending),
            "待采",
            len(pending),
            flush=True,
        )
        if not args.merge and not args.summary:
            order = sorted(
                pending,
                key=lambda u: hashlib.sha256(("monthly-v3:" + u).encode()).digest(),
            )
            collect(stage, order[: args.limit])
            remaining = len(pending - cached(stage))
            print("全池剩余", remaining)
            if remaining and not args.limit:
                raise SystemExit(1)


if __name__ == "__main__":
    main()
