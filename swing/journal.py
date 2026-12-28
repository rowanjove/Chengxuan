"""首页每天第一份有效快照。只记录观察结果，绝不推定成交。"""

import json
import os
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4
from collections import Counter
from .store import encode, read, put
from . import VERSION

FOLDER = Path("output/live/shortlist")
HORIZONS = (1, 5, 20)


def eligible(pick):
    if pick.get("eligible") is not True:
        return False
    bounds = pick.get("bounds")
    return (
        isinstance(bounds, (tuple, list))
        and len(bounds) == 2
        and all(isinstance(v, (int, float)) for v in bounds)
        and 0 < bounds[0] <= bounds[1] < float("inf")
    )


def due(root, days, day):
    if day not in days:
        return
    index = days.index(day)
    for age in HORIZONS:
        if index < age:
            continue
        start = days[index - age]
        old = root / FOLDER / (start + ".json")
        if not old.is_file():
            continue
        try:
            prior = json.loads(old.read_text("utf8"))
            if prior["session"] != start:
                continue
            for p in prior["picks"][:5]:
                if isinstance(p.get("uid"), str) and p.get("price"):
                    yield start, age, p
        except (ValueError, TypeError, KeyError, AttributeError, OSError):
            continue


def refresh_due(root, db, ak, pool, days, day):
    """补查待复盘证券的日线。单项失败标记待核，不能阻断全体日更。"""
    from .quotes import symbol
    from .data import factors, fetch_history

    symbols = {p["uid"] for _, _, p in due(root, days, day) if eligible(p)}
    for uid in sorted(symbols):
        m = pool.get(uid)
        if not m or not symbol(uid, m.get("name")) or m.get("code") != uid:
            continue
        try:
            bars = fetch_history(ak, m, day, day)
            if len(bars) != 1 or bars[0][0] != day:
                continue
            fac = factors(ak, m)
        except Exception:
            # 行情接口的 HTTP、数据结构、限流异常均不得生成已核标记。
            continue
        with db:
            put(db, "bar", uid, day, bars[0][1], "新浪日线")
            for d, b in fac:
                put(db, "factor", uid, d, b, "新浪 qfq-factor")
            put(db, "checked", uid, day, dict(factor=True), "新浪")


def freeze(path, record):
    """先写完整临时文件，最终路径只创建一次。Windows 同卷重命名拒绝覆盖。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid4().hex + ".tmp")
    try:
        tmp.write_text(encode(record), "utf8")
        if os.name == "nt":
            tmp.rename(path)
        else:
            os.link(tmp, path)
    except FileExistsError:
        return False
    finally:
        tmp.unlink(missing_ok=True)
    return True


def mark_listed(frame, pick, start, end, age):
    if not eligible(pick):
        return dict(status="入选日资格待核", excluded=True)
    pending = dict(status="行情待核")
    if start not in frame.index or end not in frame.index or "open" not in frame:
        return pending
    past, last = frame.loc[start], frame.loc[end]
    if (
        abs(past.close - float(pick["price"])) > 0.00001
        or last.volume <= 0
        or last.open <= 0
    ):
        return pending
    if "批量" in str(last.get("source", "")) or "批量" in str(past.get("source", "")):
        return dict(status="快照待核")
    if age == 1:
        if abs(last.scale / past.scale - 1) > 1e-8:
            return dict(status="权益变化，跳过")
        lo, hi = pick["bounds"]
        return dict(
            status="开盘在区间内" if lo <= last.open <= hi else "开盘超界，跳过",
            opening=float(last.open),
        )
    if past.c <= 0 or last.c <= 0:
        return pending
    return dict(status="收盘观察", change=float(last.c / past.c - 1))


def mark_nav(pick, cache, session, stamp, age):
    row = cache.get("rows", {}).get(pick["uid"], {})
    if not (
        cache.get("at", "")[:10] == session
        and cache["at"] <= stamp
        and pick["date"] < row.get("date", "") <= session
        and (row.get("price") or 0) > 0
    ):
        return dict(status="净值未更新")
    if row.get("buy") != "开放申购" or row.get("sell") != "开放赎回":
        return dict(status="申赎待核，跳过")
    change = row["price"] / float(pick["price"]) - 1
    return dict(
        status=("净值回升" if change > 0 else "尚未回升")
        if age == 1
        else "单位净值变化",
        date=row["date"],
        change=change,
    )


def record(root, db, data, report, cache):
    day, stamp = data["session"], data["created"]
    if not (
        data["forward"]
        and day + "T15:10:00" <= report["cut"] <= stamp <= day + "T21:00:00"
        and report["purpose"] == "daily"
        and not report.get("errors")
    ):
        return False
    folder = root / FOLDER
    path = folder / (day + ".json")
    if path.exists():
        return False
    cal = read(db, "calendar", report["cut"], wm=report["wm"])
    days = cal[-1]["days"] if cal else []
    if day not in days:
        return False
    j = days.index(day)
    if j + 1 >= len(days) or days[j + 1] != data["next"]:
        return False
    if any(not p["uid"].startswith("of") and not eligible(p) for p in data["picks"]):
        return False
    checks = []
    for start, age, p in due(root, days, day):
        if p["uid"].startswith("of"):
            result = mark_nav(p, cache, day, stamp, age)
        elif not eligible(p):
            result = dict(
                status="旧版未区分" if "eligible" not in p else "入选日资格待核",
                excluded=True,
            )
        elif not any(
            x["day"] == day and x.get("factor")
            for x in read(db, "checked", report["cut"], p["uid"], report["wm"])
        ):
            result = dict(status="日线或因子待核")
        else:
            from .signals import frame

            try:
                f = frame(
                    db,
                    p["uid"],
                    report["cut"],
                    report["wm"],
                    str(date.fromisoformat(start) - timedelta(days=90)),
                )
                result = mark_listed(f, p, start, day, age)
            except (
                ValueError,
                KeyError,
                IndexError,
                ArithmeticError,
                AttributeError,
            ):
                result = dict(status="行情待核")
        checks.append(
            dict(uid=p["uid"], name=p["name"], origin=start, age=age, **result)
        )
    return freeze(
        path,
        dict(
            version=VERSION,
            qualification=1,
            session=day,
            created=stamp,
            cut=report["cut"],
            wm=report["wm"],
            source=report["hash"],
            run=data["run"],
            picks=data["picks"],
            notes=data["notes"],
            checks=checks,
        ),
    )


def summary(root):
    files = sorted((root / FOLDER).glob("????-??-??.json"))
    seen = empty = damaged = legacy = 0
    stats = Counter()
    latest = []
    for path in files:
        try:
            data = json.loads(path.read_text("utf8"))
            if data["session"] != path.stem:
                raise ValueError
            counts = Counter(
                x["status"]
                for x in data["checks"]
                if x["age"] == 1
                and not x.get("excluded")
                and (x["uid"].startswith("of") or data.get("qualification") == 1)
            )
            legacy += sum(
                p["uid"].startswith("sh") and "eligible" not in p for p in data["picks"]
            )
            empty += int(not data["picks"])
            stats.update(counts)
            latest = data["checks"]
            seen += 1
        except (ValueError, TypeError, KeyError, OSError, AttributeError):
            damaged += 1
    return dict(
        days=seen,
        empty=empty,
        damaged=damaged,
        legacy=legacy,
        stats=stats,
        latest=latest,
    )
