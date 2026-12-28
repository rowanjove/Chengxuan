"""补齐本地通达信包的缺口，单独缓存，失败可续跑。"""

from pathlib import Path
import sqlite3
import json
import time
import zipfile
import sys
from .store import connect, ROOT, read, now
from .data import fetch_history, factors


def fill(path, archive):
    import akshare as ak

    live = connect(path)
    pool = {m["uid"]: m for m in read(live, "meta", now()) if m["kind"] != "otc"}
    live.close()
    with zipfile.ZipFile(archive) as z:
        have = {n[-12:-4] for n in z.namelist()}
    cache = sqlite3.connect(path.parent / "gaps.sqlite", timeout=45)
    cache.execute(
        "create table if not exists extra(uid text,task text,seen text,body text,primary key(uid,task,seen))"
    )
    done = {
        (r[0], r[1])
        for r in cache.execute(
            "select uid,task from extra where seen>=?", (now()[:10],)
        )
    }
    tasks = [(u, "bars") for u in sorted(pool) if u not in have] + [
        (u, "adjust")
        for u in sorted(pool)
        if u.startswith("bj") or u not in have or pool[u]["kind"] == "etf"
    ]
    fail = 0
    for i, (u, t) in enumerate(tasks):
        if (u, t) in done:
            continue
        try:
            rows = (
                fetch_history(ak, pool[u], "1990-01-01", now()[:10])
                if t == "bars"
                else factors(ak, pool[u])
            )
            with cache:
                cache.execute(
                    "insert into extra values(?,?,?,?)", (u, t, now(), json.dumps(rows))
                )
            if i % 25 == 0:
                print(i, u, t, len(rows), flush=True)
            fail = 0
        except Exception as exc:
            print("失败", u, t, type(exc).__name__, flush=True)
            fail += 1
            if fail >= 6:
                break
            time.sleep(2 * fail)
        time.sleep(0.45)
    cache.close()


if __name__ == "__main__":
    fill(ROOT / "local/live.sqlite", Path(sys.argv[1]))
