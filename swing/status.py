"""使用 BaoStock 公开接口按实际交易日缓存不复权参考价、风险状态和退市档案。"""

import json
import sqlite3
import socket
import time
from .store import ROOT, now, config


def rows(result):
    while result.next():
        yield dict(zip(result.fields, result.get_row_data(), strict=True))
    if result.error_code != "0":
        raise ValueError(result.error_code)


def collect(home=ROOT):
    import baostock as bs

    cfg = config(home)
    db = sqlite3.connect(home / "local/status.sqlite", timeout=45)
    db.execute(
        "create table if not exists records(uid text,task text,seen text,body text,primary key(uid,task,seen))"
    )

    def save(u, t, values):
        with db:
            db.execute(
                "insert into records values(?,?,?,?)", (u, t, now(), json.dumps(values))
            )

    old = socket.getdefaulttimeout()
    socket.setdefaulttimeout(35)
    try:
        if bs.login().error_code != "0":
            raise ValueError("BaoStock 连接失败")
        known = db.execute(
            "select body from records where task='basic' and seen>=? order by seen desc limit 1",
            (now()[:10],),
        ).fetchone()
        base = json.loads(known[0]) if known else list(rows(bs.query_stock_basic()))
        if not base:
            raise ValueError("空名册")
        if not known:
            save("all", "basic", base)
        retired = [
            r["code"].replace(".", "")
            for r in base
            if r["status"] == "0" and r["type"] == "1"
        ]
        stock = {r["code"].replace(".", "") for r in base if r["type"] == "1"}
        done = {
            (u, t)
            for u, t in db.execute(
                "select uid,task from records where seen>=?", (now()[:10],)
            )
        }
        errors = 0
        validation = [
            "sh600053",
            "sh600180",
            "sz000004",
            "sh688121",
            "sz002717",
            "sz300750",
        ]
        jobs = (
            [
                (u, "status")
                for u in dict.fromkeys(cfg["watch"] + validation)
                if u in stock
            ]
            + [(u, "adjust") for u in retired]
            + [(u, "retired") for u in ("sz000022", "sz000043") if u in retired]
        )
        for i, (u, t) in enumerate(jobs):
            if (u, t) in done:
                continue
            code = u[:2] + "." + u[2:]
            try:
                if t in ("status", "retired"):
                    data = list(
                        rows(
                            bs.query_history_k_data_plus(
                                code,
                                "date,code,open,high,low,close,preclose,volume,amount,tradestatus,isST,adjustflag",
                                start_date=cfg["history_start"]
                                if t == "status"
                                else "1990-01-01",
                                adjustflag="3",
                            )
                        )
                    )
                    if not data or any(
                        r["code"] != code or r["adjustflag"] != "3" for r in data
                    ):
                        raise ValueError("非原价")
                    if t == "retired":
                        data = [
                            (
                                r["date"],
                                {
                                    k: float(r[k])
                                    for k in (
                                        "open",
                                        "high",
                                        "low",
                                        "close",
                                        "amount",
                                        "volume",
                                    )
                                },
                            )
                            for r in data
                            if r["tradestatus"] == "1" and float(r["volume"] or 0) > 0
                        ]
                else:
                    data = [
                        [r["dividOperateDate"], float(r["backAdjustFactor"])]
                        for r in rows(
                            bs.query_adjust_factor(code=code, start_date="1990-01-01")
                        )
                    ]
                save(u, t, data)
                if i < 5 or i % 50 == 0:
                    print(i, u, len(data), flush=True)
                errors = 0
            except Exception as exc:
                print("失败", u, type(exc).__name__, flush=True)
                errors += 1
                if errors >= 4:
                    break
                time.sleep(errors * 3)
            time.sleep(0.12)
    finally:
        db.close()
        socket.setdefaulttimeout(old)
        bs.logout()


if __name__ == "__main__":
    collect()
