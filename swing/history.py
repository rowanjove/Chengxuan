"""版本化日线块。ZIP 只读不解压，原始记录无损保存，缺成交的行不进入指标。"""

from collections import Counter, defaultdict
from datetime import date
from functools import lru_cache
import hashlib
import json
import re
import sqlite3
import zipfile
import zlib
import numpy as np
from .store import now, put, read, mark, encode, atomic

KEY = "1900-01-01"
DT = np.dtype(
    [
        ("date", "<u4"),
        ("open", "<u4"),
        ("high", "<u4"),
        ("low", "<u4"),
        ("close", "<u4"),
        ("amount", "<f4"),
        ("volume", "<u4"),
        ("flags", "<u4"),
    ]
)
FIELDS = ("open", "high", "low", "close", "amount", "volume")


def num(day):
    return int(day[:10].replace("-", ""))


@lru_cache(maxsize=40000)
def iso(n):
    return date(n // 10000, n // 100 % 100, n % 100).isoformat()


@lru_cache(maxsize=1)
def calendar():
    return {
        int(str(d).replace("-", ""))
        for d in np.arange("1989-01-01", "2100-01-01", dtype="datetime64[D]")
    }


def decode(raw):
    if not raw or len(raw) % 32 or len(raw) > 32 * 40000:
        raise ValueError("记录长度异常")
    a = np.frombuffer(raw, DT)
    d = a["date"]
    if np.any(d[1:] <= d[:-1]):
        raise ValueError("日期乱序或重复")
    return a


def volume(a):
    v = a["volume"].astype(np.uint64)
    flag = a["flags"]
    large = (flag >> 16) == 0xC364
    tail = flag[large] & 65535
    if np.any(tail >= 100):
        raise ValueError("成交量扩展位异常")
    v[large] = v[large] * 100 + tail
    return v


def valid(a):
    low, h, o, c, v, amt = (
        a[k] for k in ("low", "high", "open", "close", "volume", "amount")
    )
    return (
        (low > 0)
        & (o >= low)
        & (c >= low)
        & (h >= o)
        & (h >= c)
        & (v > 0)
        & (amt > 0)
        & np.isfinite(amt)
    )


def cached(path, table):
    if not path.is_file():
        return {}
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    try:
        task = "'adjust'" if table == "factors" else "task"
        return {
            (u, k): (stamp, json.loads(body))
            for u, k, stamp, body in conn.execute(
                f"select uid,{task},seen,body from {table} order by seen"
            )
        }
    finally:
        conn.close()


def sync_adjustments(db, folder):
    """增量并入已完成的外部因子，忽略尚未提交的采集事务。"""
    path = folder / "gaps.sqlite"
    if not path.is_file():
        return 0
    old = {
        r["uid"]: r["seen"]
        for r in read(db, "adjustment", now())
        if r["source"] == "新浪 qfq-factor"
    }
    imported = 0
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        with db:
            for u, seen, body in conn.execute(
                "select uid,seen,body from extra where task='adjust' order by seen"
            ):
                if old.get(u, "") >= seen or seen > now():
                    continue
                factors = sorted(
                    (d, float(v["s"]), float(v.get("u", 0)))
                    for d, v in json.loads(body)
                    if d <= seen[:10]
                )
                if not factors or any(
                    s <= 0 or not np.isfinite(s + v) for d, s, v in factors
                ):
                    continue
                imported += put(
                    db,
                    "adjustment",
                    u,
                    KEY,
                    dict(points=factors),
                    "新浪 qfq-factor",
                    seen,
                )
    finally:
        conn.close()
    return imported


def supplements(db, folder):
    states = cached(folder / "status.sqlite", "records")
    basics = {}
    with db:
        for (uid, k), (seen, rows) in states.items():
            if k == "basic":
                for r in rows:
                    u = r["code"].replace(".", "")
                    if r["type"] not in ("1", "5") or not r["ipoDate"]:
                        continue
                    basics[u] = r
                    put(db, "listing", u, KEY, r, "BaoStock stock_basic", seen)
            if k == "status":
                for r in rows:
                    if (
                        not r["preclose"]
                        or r["isST"] not in ("0", "1")
                        or r["tradestatus"] not in ("0", "1")
                    ):
                        continue
                    put(
                        db,
                        "trade",
                        uid,
                        r["date"],
                        dict(
                            ref=float(r["preclose"]),
                            halt=r["tradestatus"] == "0",
                            status="ST" if r["isST"] == "1" else "正常",
                            close=float(r["close"] or 0),
                        ),
                        "BaoStock 不复权",
                        seen,
                    )
    extra = cached(folder / "gaps.sqlite", "extra")
    rights = cached(folder / "rights.sqlite", "factors")
    for (uid, task), (seen, rows) in {**rights, **states, **extra}.items():
        if task == "basic" or task == "status" or not rows:
            continue
        with db:
            if task in ("bars", "retired"):
                for d, b in rows:
                    if (
                        d <= seen[:10]
                        and not db.execute(
                            "select 1 from facts where kind='bar' and uid=? and day=? and source not like '%批量%' and source not in ('新浪补缺','BaoStock 退市原价')",
                            (uid, d),
                        ).fetchone()
                    ):
                        put(
                            db,
                            "bar",
                            uid,
                            d,
                            b,
                            "新浪补缺" if task == "bars" else "BaoStock 退市原价",
                            seen,
                        )
            elif task == "adjust":
                sina = isinstance(rows[0][1], dict)
                factors = sorted(
                    (d, float(v["s"]), float(v["u"]))
                    if sina
                    else (d, 1 / float(v), 0.0)
                    for d, v in rows
                    if d <= seen[:10]
                )
                if not factors or any(
                    s <= 0 or not np.isfinite(s + u) for d, s, u in factors
                ):
                    continue
                put(
                    db,
                    "adjustment",
                    uid,
                    KEY,
                    dict(points=factors),
                    "新浪 qfq-factor" if sina else "BaoStock 后复权",
                    seen,
                )
    return basics


def import_zip(db, path, folder, out):
    stamp = now()
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    with zipfile.ZipFile(path) as z:
        entries = {}
        total = 0
        for f in z.infolist():
            if f.is_dir():
                continue
            total += f.file_size
            if total > 3_000_000_000 or f.file_size > 32 * 40000:
                raise ValueError("包超出日线容量")
            name = f.filename.lower().replace(chr(92), "/")
            m = re.fullmatch(
                r"(?:vipdoc/)?(sh|sz|bj)/lday/((?:sh|sz|bj)[0-9]{6})\.day", name
            )
            if not m:
                continue
            u = m[2]
            if not u.startswith(m[1]) or u in entries:
                raise ValueError("市场或代码重复冲突")
            entries[u] = f
        if not entries or z.testzip():
            raise ValueError("压缩包结构或 CRC 错误")
        basics = supplements(db, folder)
        stamp = now()
        pool = {m["uid"]: m for m in read(db, "meta", stamp) if m["kind"] != "otc"}
        if not pool:
            raise ValueError("请先更新交易所名册")
        for u, r in basics.items():
            if (
                u not in pool
                and r["status"] == "0"
                and r["type"] == "1"
                and r["outDate"]
            ):
                pool[u] = dict(
                    name=r["code_name"],
                    board="历史退市待核",
                    kind="stock",
                    listed=r["ipoDate"],
                    end=r["outDate"],
                )
        stockdays = calendar()
        snap = {r["uid"]: r for r in read(db, "bar", stamp)}
        stats = defaultdict(Counter)
        issues = defaultdict(list)
        current = {r["uid"]: r for r in read(db, "history", stamp)}
        for u, m in pool.items():
            s = stats[m["board"]]
            s["应有"] += 1
            if u not in entries:
                s["包内缺失"] += 1
                issues["缺失"].append(u)
                continue
            raw = z.read(entries[u])
            divisor = 100 if m["kind"] == "stock" else 1000
            try:
                a = decode(raw)
                if not stockdays.issuperset(a["date"].tolist()) or a["date"][-1] > num(
                    stamp
                ):
                    raise ValueError("无效或未来日期")
                ok = valid(a)
                v = volume(a)
                if not ok.any():
                    raise ValueError("没有有效交易")
                i = np.flatnonzero(ok)[-1]
                d = iso(int(a["date"][i]))
                first = iso(int(a["date"][np.argmax(ok)]))
                if u in current and (
                    current[u]["last"] > d or current[u]["first"] < first
                ):
                    raise ValueError("历史区间缩短，保留旧块")
                px = float(a["close"][i]) / divisor
                if u in snap and snap[u]["day"] == d:
                    x = snap[u]
                    if abs(px - x["close"]) > 0.0001:
                        raise ValueError("收盘价与独立截面冲突")
                    s["同日收盘吻合"] += 1
                    if v[i] != x["volume"]:
                        issues["成交量差异"].append([u, d, int(v[i]), x["volume"]])
                info = dict(
                    first=first,
                    last=d,
                    price=px,
                    rows=int(ok.sum()),
                    invalid=int((~ok).sum()),
                    divisor=divisor,
                    sha256=hashlib.sha256(raw).hexdigest(),
                    board=m["board"],
                )
                if u in snap and snap[u]["day"] == d and v[i] != snap[u]["volume"]:
                    info["volume_conflict"] = True
                with db:
                    if put(db, "history", u, KEY, info, "通达信日线", stamp):
                        db.execute(
                            "insert into daily_blocks values(last_insert_rowid(),?)",
                            (zlib.compress(raw, 1),),
                        )
                        s["新增或变化"] += 1
                s["成功"] += 1
                s["有效日线"] += info["rows"]
                s["剔除行"] += info["invalid"]
                s["扩展成交量"] += int(np.sum(a["flags"] >> 16 == 0xC364))
            except ValueError as exc:
                s["拒绝"] += 1
                issues[str(exc)].append(u)
        result = dict(
            archive=digest,
            stamp=stamp,
            files=len(entries),
            stats=stats,
            issues=issues,
        )
        with db:
            put(
                db,
                "archive",
                digest,
                KEY,
                dict(
                    files=len(entries),
                    symbols={u: entries[u].CRC for u in pool if u in entries},
                ),
                "通达信 ZIP",
                stamp,
            )
        result["watermark"] = mark(db)
        atomic(out / "history" / (stamp.replace(":", "") + ".json"), encode(result))
        return result


def block(db, info, cut):
    raw = zlib.decompress(
        db.execute(
            "select body from daily_blocks where id=?", (info["id"],)
        ).fetchone()[0]
    )
    if hashlib.sha256(raw).hexdigest() != info["sha256"]:
        raise ValueError("日线块校验失败")
    a = decode(raw)
    a = a[valid(a) & (a["date"] <= num(cut))]
    return dict(
        date=a["date"],
        volume=volume(a).astype(float),
        amount=a["amount"].astype(float),
        **{k: a[k] / info["divisor"] for k in FIELDS[:4]},
    )


def merged(db, info, bars, cut):
    """手工校正和正式日线优先于 ZIP。批量快照只填缺日。"""
    b = block(db, info, cut)
    days = b["date"]
    edits = {
        num(r["day"]): r
        for r in bars
        if r["day"] <= cut[:10] and r.get("volume", 0) > 0 and r["day"] >= info["first"]
    }
    if not edits:
        return b
    idx = np.searchsorted(days, list(edits))
    updates = {
        d: r
        for i, (d, r) in zip(idx, edits.items())
        if i == len(days) or days[i] != d or "批量" not in r["source"]
    }
    if not updates:
        return b
    target = np.union1d(days, list(updates))
    old = np.searchsorted(target, days)
    new = np.searchsorted(target, list(updates))
    data = {"date": target}
    for k in FIELDS:
        data[k] = np.empty(len(target))
        data[k][old] = b[k]
        data[k][new] = [r[k] for r in updates.values()]
    return data


def points(adj, factors):
    if factors and (
        not adj
        or adj["source"].startswith("BaoStock")
        or any(r["source"] != "新浪 qfq-factor" for r in factors)
        or max(r["seen"] for r in factors) >= adj["seen"]
    ):
        return [(r["day"], r["s"], r.get("u", 0)) for r in factors]
    return adj["points"] if adj else []


def scales(data, pts, actions=()):
    dates = data["date"]
    prev = np.roll(data["close"], 1)
    mult = np.ones(len(dates))
    if pts:
        indices = np.searchsorted([num(p[0]) for p in pts], dates, side="right")
        s = np.array([1.0] + [p[1] for p in pts])[indices]
        u = np.array([0.0] + [p[2] for p in pts])[indices]
        changed = np.flatnonzero(indices[1:] != indices[:-1]) + 1
        ref = (prev[changed] / s[changed - 1] - u[changed - 1] + u[changed]) * s[
            changed
        ]
        mult[changed] = prev[changed] / ref
    for row in actions:
        i = np.searchsorted(dates, num(row["day"]))
        if 0 < i < len(dates) and dates[i] == num(row["day"]):
            mult[i] = (
                prev[i] * row["ratio"] / (prev[i] - row.get("price_cash", row["cash"]))
            )
    if not np.isfinite(mult).all() or np.any(mult <= 0):
        raise ValueError("复权序列无效")
    return np.cumprod(mult)
