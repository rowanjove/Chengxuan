"""核对双轨与宽基过滤模拟交易涉及的北交所股票历史代码和当日简称。"""

from datetime import date, timedelta
import time
from .store import ROOT, read, put, connect, now
from .disclosures import notices

# 北交所新旧代码对照表，按稳定 ID 保持交易链。
MAPPING = "https://www.bse.cn/service/code_mapping.html"
SWITCH = "2025-10-09"
OLD = {
    "920058": "834058",
    "920478": "430478",
    "920261": "834261",
    "920508": "835508",
    "920592": "837592",
    "920892": "836892",
    "920010": "831010",
    "920670": "835670",
    "920790": "839790",
    "920429": "833429",
    "920394": "833394",
    "920047": "430047",
    "920981": "871981",
}
DAYS = {
    "920058": ("2024-10-30", "2024-11-04"),
    "920478": ("2024-11-13", "2024-12-12"),
    "920261": ("2025-05-13", "2025-05-29", "2025-06-09", "2025-06-23"),
    "920508": ("2024-04-17", "2024-05-06"),
    "920592": ("2024-11-12", "2024-11-25"),
    "920892": ("2024-11-19", "2024-12-10"),
    "920010": ("2024-11-25", "2024-12-06"),
    "920670": ("2024-11-26", "2024-12-17"),
    "920790": ("2024-12-11", "2024-12-26"),
    "920429": ("2025-04-09", "2025-04-24"),
    "920394": ("2025-09-01", "2025-09-19"),
    "920047": ("2025-01-06", "2025-02-25", "2026-07-22", "2026-07-27"),
    "920981": ("2026-07-28", "2026-07-31"),
}


def historical(code, d):
    return OLD.get(code, code) if d < SWITCH else code


def collect(db):
    import akshare as ak

    with db:
        for code, old in OLD.items():
            put(
                db,
                "identity_switch",
                "bj" + code,
                SWITCH,
                dict(old=old, new=code),
                MAPPING,
            )
    done = {(r["uid"], r["day"]) for r in read(db, "bj_notice_check", now())}
    for code, dates in DAYS.items():
        for start, end in zip(dates[::2], dates[1::2], strict=True):
            fetch_notices(db, ak, code, start, end, done)
    fetch_names(db, ak)


def fetch_notices(db, ak, code, start, end, done):
    uid = "bj" + code
    if (uid, end) in done:
        return
    start = str(date.fromisoformat(start) - timedelta(days=31))
    try:
        df = ak.stock_individual_notice_report(
            symbol=code, start_date=start, end_date=end
        )
        if df.empty:
            return
        n = notices(
            db,
            df.to_dict("records"),
            {code: uid, OLD[code]: uid},
            start,
            end,
            "东财·北交所公司公告",
        )
        with db:
            put(
                db,
                "bj_notice_check",
                uid,
                end,
                dict(start=start, rows=len(df)),
                "东财公告",
            )
        print(uid, len(df), n, flush=True)
    except Exception as e:
        print(uid, type(e).__name__, flush=True)
    time.sleep(1)


def fetch_names(db, ak):
    known = {(r["uid"], r["day"]) for r in read(db, "bj_name", now())}
    cache = {}
    fails = 0
    for code, pair in DAYS.items():
        for d in pair:
            if ("bj" + code, d) in known:
                continue
            try:
                if d not in cache:
                    cache[d] = ak.stock_margin_detail_bse(
                        date=d.replace("-", "")
                    ).to_dict("records")
                    time.sleep(0.7)
                name = next(
                    (
                        r["证券简称"]
                        for r in cache[d]
                        if r["证券代码"] == historical(code, d)
                    ),
                    None,
                )
                if name:
                    with db:
                        put(
                            db,
                            "bj_name",
                            "bj" + code,
                            d,
                            dict(name=name, code=historical(code, d)),
                            "https://www.bse.cn/disclosure/rzrq_trans_list.html",
                        )
                print(code, d, len(cache[d]), name, flush=True)
                fails = 0
            except Exception as e:
                print(type(e).__name__, flush=True)
                fails += 1
                if fails >= 3:
                    return


if __name__ == "__main__":
    db = connect(ROOT / "local/live.sqlite")
    try:
        collect(db)
    finally:
        db.close()
