"""固定历史队列，公开不复权日状态。单证券一次抓取，分块存储。"""

import hashlib
import json
from array import array
import math
import re
import socket
import time
from datetime import date
from .store import ROOT, connect, put, read, now
from .status import rows

START = "2016-01-01"
END = "2021-12-31"


def status_blocks(db, cut, wm, last_only=False):
    """只按 ID 排序，每次解析一个证券区间，遵守原始水位。"""
    payload = "json_extract(payload,'$.values[#-1]')" if last_only else "payload"
    sql = f"""SELECT uid,day,source,{payload} AS body FROM facts
        WHERE id IN (SELECT max(id) FROM facts WHERE kind='status_history'
        AND day<=? AND published<=? AND seen<=? AND id<=? GROUP BY uid,day,tag)"""
    for r in db.execute(sql, (cut[:10], cut, cut, wm)):
        if not r["body"]:
            continue
        data = json.loads(r["body"])
        if last_only:
            data = dict(values=[data], end=data[0])
        yield dict(data, uid=r["uid"], day=r["day"], source=r["source"])


class TradeSeries:
    """共享交易日索引，逐日保存双精度价格和状态，特殊限价原样保留。"""

    def __init__(self, index, rows):
        self.index = index
        self.prices = array("d", [0.0]) * (2 * len(index))
        self.flags = bytearray(len(index))
        self.special = {}
        for day, row in rows.items():
            i = index.get(day)
            if i is None:
                continue
            if (
                row["status"] not in ("正常", "ST")
                or "up" in row
                or "down" in row
                or row.get("ref") is None
                or row.get("close") is None
            ):
                self.special[day] = row
                continue
            self.prices[2 * i] = row["ref"]
            self.prices[2 * i + 1] = row["close"]
            self.flags[i] = (
                1 | (int(row["status"] == "ST") << 1) | (int(row["halt"]) << 2)
            )

    def get(self, day, default=None):
        i = self.index.get(day)
        if i is None or not self.flags[i]:
            return self.special.get(day, default)
        return dict(
            ref=self.prices[2 * i],
            close=self.prices[2 * i + 1],
            status="ST" if self.flags[i] & 2 else "正常",
            halt=bool(self.flags[i] & 4),
        )


def cohort(listings):
    by_board = {"沪主板": [], "深主板": [], "创业板": []}
    for r in listings:
        u = r["uid"]
        if (
            r["type"] != "1"
            or not r["ipoDate"]
            or r["ipoDate"] >= START
            or (r["outDate"] and r["outDate"] < START)
        ):
            continue
        if not re.fullmatch(r"(sh60|sz00|sz30)\d{4}", u):
            continue
        board = {"sh60": "沪主板", "sz00": "深主板", "sz30": "创业板"}[u[:4]]
        by_board[board].append(u)

    def key(u):
        return hashlib.sha256(("monthly-v3:" + u).encode()).digest()

    return {u: b for b, ids in by_board.items() for u in sorted(ids, key=key)[:50]}


def compact(records, u, start, end):
    out = []
    for r in records:
        d = r["date"]
        if (
            date.fromisoformat(d).isoformat() != d
            or not start <= d <= end
            or (out and out[-1][0] >= d)
            or r["code"] != u[:2] + "." + u[2:]
            or r["adjustflag"] != "3"
            or r["isST"] not in ("0", "1")
            or r["tradestatus"] not in ("0", "1")
        ):
            raise ValueError("状态字段异常")
        ref, close = float(r["preclose"] or 0), float(r["close"] or 0)
        halt = r["tradestatus"] == "0"
        if not math.isfinite(ref + close):
            raise ValueError("无效前收或收盘价")
        if not halt and min(ref, close) <= 0:
            continue
        out.append([d, ref, close, int(r["isST"]), int(halt)])
    if not out:
        raise ValueError("无状态行")
    return out


def recent_cohort(listings):
    ids = cohort(listings)
    star = sorted(
        (
            r["uid"]
            for r in listings
            if r["type"] == "1"
            and re.fullmatch("sh688[0-9]{3}", r["uid"])
            and r["ipoDate"]
            and r["ipoDate"] < "2022-01-01"
        ),
        key=lambda u: hashlib.sha256(("monthly-v3:" + u).encode()).digest(),
    )
    ids.update({u: "科创板" for u in star[:50]})
    return {
        r["uid"]: ids[r["uid"]]
        for r in listings
        if r["uid"] in ids and (not r["outDate"] or r["outDate"] >= "2022-01-01")
    }


def trading_days(blocks, individual, start, end):
    values = {}
    for row in blocks:
        if row["day"] > end or row["end"] < start:
            continue
        for d, ref, close, st, halt in row["values"]:
            if start <= d <= end:
                values[d] = dict(
                    day=d,
                    ref=ref,
                    close=close,
                    status="ST" if st else "正常",
                    halt=bool(halt),
                    source=row["source"],
                )
    for row in individual:
        d = row["day"]
        if not start <= d <= end:
            continue
        prev = values.get(d)
        if (
            prev
            and not row.get("verified")
            and any(row[k] != prev[k] for k in ("ref", "close", "status", "halt"))
        ):
            values[d] = dict(row, halt=True, status="冲突")
        else:
            values[d] = row
    return values


def collect(db, recent=False):
    import baostock as bs
    from .store import mark

    start, end = (
        ("2022-01-01", min(now()[:10], "2026-12-25")) if recent else (START, END)
    )
    ids = (recent_cohort if recent else cohort)(read(db, "listing", now()))
    done = {
        r["uid"]
        for r in status_blocks(db, now(), mark(db))
        if r["day"] == start and r["end"] == end
    }
    socket.setdefaulttimeout(12)
    if bs.login().error_code != "0":
        raise ValueError("BaoStock 连接失败")
    try:
        fail = 0
        for i, u in enumerate(sorted(ids)):
            if u in done:
                continue
            try:
                data = compact(
                    rows(
                        bs.query_history_k_data_plus(
                            u[:2] + "." + u[2:],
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
                with db:
                    put(
                        db,
                        "status_history",
                        u,
                        start,
                        dict(end=end, values=data),
                        "BaoStock 历史状态 · 原价",
                    )
                if i % 10 == 0:
                    print(i, len(ids), u, len(data), flush=True)
                fail = 0
            except Exception as exc:
                print("失败", u, type(exc).__name__, str(exc)[:60], flush=True)
                fail += 1
                if fail >= 3:
                    raise
                bs.logout()
                time.sleep(2)
                if bs.login().error_code != "0":
                    raise ValueError("重连失败")
            time.sleep(0.35)
    finally:
        bs.logout()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--recent", action="store_true")
    args = parser.parse_args()
    db = connect(ROOT / "local/live.sqlite")
    try:
        collect(db, args.recent)
    finally:
        db.close()
