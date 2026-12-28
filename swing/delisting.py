"""退市整理期独立于 isST。按生效日覆盖已知状态，不补造缺失交易行。"""

import csv
from contextlib import closing
from datetime import date
from .store import ROOT, connect, read, now, put


def apply_window(history, window):
    if not window:
        return
    first, end = window["day"], window["end"]
    for day, row in history.items():
        if first <= day <= end and row.get("status") != "冲突":
            history[day] = dict(
                row,
                status="退市整理",
                source=window["url"],
                halt=row["halt"]
                or (
                    day == first
                    and not (row.get("verified") and row.get("up") and row.get("down"))
                ),
            )


def import_windows(db):
    cut = now()
    listing = {r["uid"]: r for r in read(db, "listing", cut) if r["type"] == "1"}
    changes = {
        (r["uid"], r["day"]): r
        for r in read(db, "event", cut)
        if r["source"] == "深交所简称变更" and r["title"].endswith("退")
    }
    with (ROOT / "templates/退市整理依据.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if len(rows) != 107 or len({r["证券"] for r in rows}) != 107:
        raise ValueError("整理期依据不完整或重复")
    added = 0
    with db:
        for r in rows:
            u, d, published, url = (
                r[k] for k in ("证券", "生效日", "依据日期", "来源")
            )
            if u not in listing:
                raise ValueError("名册缺少 " + u)
            end = listing[u]["outDate"]
            if not end or not date.fromisoformat(published) <= date.fromisoformat(
                d
            ) < date.fromisoformat(end):
                raise ValueError("日期或身份冲突 " + u)
            if u.startswith("sz"):
                if (u, d) not in changes or changes[u, d]["url"] != url:
                    raise ValueError("请先同步深交所简称变更 " + u)
            elif (
                not url.startswith(
                    "https://static.cninfo.com.cn/finalpage/" + published + "/"
                )
                or len(r["SHA256"]) != 64
            ):
                raise ValueError("来源异常 " + u)
            added += put(
                db,
                "delist_window",
                u,
                d,
                dict(end=end, url=url, basis_date=published, digest=r["SHA256"]),
                "退市整理·生效记录",
                published=published + "T00:00:00",
            )
    return added


if __name__ == "__main__":
    with closing(connect(ROOT / "local/live.sqlite")) as db:
        print("新增退市整理区间", import_windows(db))
        from .disclosures import collect

        collect(db, delisting_only=True)
