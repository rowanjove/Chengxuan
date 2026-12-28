"""场外 C 类分批预热。单位净值和分红再投资收益分开，按历史增长率构建信号。"""

import hashlib
import json
import time
import zlib
from .store import now, read, put, encode
from .data import fetch_history


def save(db, u, rows):
    raw = encode(rows).encode("utf8")
    days = [r[0] for r in rows]
    if not rows or days != sorted(set(days)):
        raise ValueError("净值日期缺失或重复")
    with db:
        if put(
            db,
            "navhistory",
            u,
            "1900-01-01",
            dict(
                first=days[0],
                last=days[-1],
                rows=len(rows),
                digest=hashlib.sha256(raw).hexdigest(),
            ),
            "天天基金单位净值及增长率",
        ):
            db.execute(
                "insert into daily_blocks values(last_insert_rowid(),?)",
                (zlib.compress(raw, 3),),
            )


def fill(db, cfg, limit):
    import akshare as ak

    old = {r["uid"]: r for r in read(db, "navhistory", now())}
    cats = {
        r["uid"]: r
        for r in read(db, "category", now())
        if r["board"] == "场外" and r["uid"] not in cfg["watch"]
    }
    if not cats:
        raise ValueError("请先更新基金分类")
    tried = {
        r[0]
        for r in db.execute("select task from attempts where task like '场外历史 %'")
    }
    queue = sorted(cats, key=lambda u: (u in old, "场外历史 " + u in tried, u[-2:], u))
    success = 0
    fails = 0
    for u in queue[:limit]:
        if u in old:
            break
        try:
            rows = fetch_history(
                ak, dict(code=u, kind="otc"), cfg["history_start"], now()[:10]
            )
            save(db, u, rows)
            success += 1
            if success % 25 == 0:
                print("已补", success, "只", flush=True)
            fails = 0
            result = "成功"
        except Exception as exc:
            result = type(exc).__name__
            fails += 1
        with db:
            db.execute(
                "insert into attempts values(NULL,?,?,?)",
                (now(), "场外历史 " + u, result),
            )
        if fails >= 3:
            break
        time.sleep(0.75)
    if fails >= 3:
        raise ValueError("连续失败，已保留成功的场外历史与错误记录")
    return success


def nav_features(rows, cooldown):
    """保持与 signals.features 相同的净值除息阈值和指数平均波动。"""
    import numpy as np
    import pandas as pd
    from .scan import closing_features

    raw = np.array([r["close"] for r in rows], dtype=float)
    if not np.isfinite(raw).all() or (raw <= 0).any():
        raise ValueError("无效净值")
    growth = np.array([r.get("growth", np.nan) for r in rows[1:]], dtype=float) / 100
    changed = (growth > -1) & (abs(raw[1:] / raw[:-1] - 1 - growth) > 0.00015)
    steps = np.ones(len(raw))
    steps[1:][changed] = raw[:-1][changed] / (raw[1:][changed] / (1 + growth[changed]))
    scales = np.cumprod(steps)
    c = raw * scales
    atr = (
        pd.Series(abs(np.diff(c)))
        .ewm(alpha=1 / 20, adjust=False, min_periods=20)
        .mean()
        .iat[-1]
    )
    return closing_features(c, c, scales[-1], atr, cooldown)


def summaries(db, cfg, cut, wm, navs):
    from .signals import classify

    out = {}
    from collections import defaultdict

    updates = defaultdict(list)
    for row in read(db, "fundsnap", cut, wm=wm):
        updates[row["uid"]].append(row)
    for info in read(db, "navhistory", cut, wm=wm):
        u = info["uid"]
        raw = zlib.decompress(
            db.execute(
                "select body from daily_blocks where id=?", (info["id"],)
            ).fetchone()[0]
        )
        if hashlib.sha256(raw).hexdigest() != info["digest"]:
            raise ValueError("净值历史校验失败")
        rows = [dict(day=d, **x) for d, x in json.loads(raw) if d <= cut[:10]]
        for row in updates[u]:
            if rows and row["day"] > rows[-1]["day"] and "growth" in row:
                if row.get("previous") != rows[-1]["day"]:
                    break
                rows.append(row)
        if len(rows) < 251:
            out[u] = f"历史 {len(rows)} 根，预热不足"
            continue
        if any("growth" not in r for r in rows[-250:]):
            out[u] = "增长率缺失，暂停"
            continue
        latest = navs.get(u)
        if latest and latest["day"] > rows[-1]["day"]:
            out[u] = "历史待衔接至最新净值"
            continue
        if (
            latest
            and latest["day"] == rows[-1]["day"]
            and abs(latest["close"] - rows[-1]["close"]) > 0.00005
        ):
            out[u] = "净值冲突"
            continue
        sig = classify(nav_features(rows, cfg["cooldown"]), cfg)
        out[u] = (
            f"{rows[-1]['day']} · {len(rows)} 根 · {sig['track']} · {sig['state']} · 仅净值代理"
        )
    return out
