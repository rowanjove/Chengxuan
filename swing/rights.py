"""可中断的 Baostock 复权核对。单连接串行取数，缓存原始因子，未返回的品种不猜测。"""

import sqlite3
import socket
import time
import json
from .store import now, ROOT, read, connect


def collect_factors(path, limit=None):
    import baostock as bs

    db = connect(path)
    pool = {i["uid"]: i for i in read(db, "meta", now())}
    db.close()
    cache = sqlite3.connect(path.parent / "rights.sqlite", timeout=45)
    cache.execute(
        "create table if not exists factors(uid text,seen text,body text,primary key(uid,seen))"
    )
    done = {
        r[0]
        for r in cache.execute(
            "select distinct uid from factors where seen>=?", (now()[:10],)
        )
    }
    symbols = [u for u in pool if u.startswith(("sh", "sz")) and u not in done]
    symbols.sort(key=lambda u: (pool[u]["kind"] != "stock", u[-3:], u))
    socket.setdefaulttimeout(15)
    if bs.login().error_code != "0":
        raise RuntimeError("BaoStock 登录失败")
    failures = 0
    start = time.time()
    try:
        for i, u in enumerate(symbols[:limit], 1):
            code = u[:2] + "." + u[2:]
            try:
                result = bs.query_adjust_factor(code=code, start_date="1990-01-01")
                if result.error_code != "0":
                    raise RuntimeError(result.error_code)
                records = []
                while result.next():
                    row = dict(zip(result.fields, result.get_row_data(), strict=True))
                    if row["code"] != code or float(row["backAdjustFactor"]) <= 0:
                        raise ValueError("错误因子")
                    records.append(
                        [row["dividOperateDate"], float(row["backAdjustFactor"])]
                    )
                if result.error_code != "0":
                    raise RuntimeError(result.error_code)
                with cache:
                    cache.execute(
                        "insert or ignore into factors values(?,?,?)",
                        (u, now(), json.dumps(records)),
                    )
                failures = 0
            except Exception as e:
                print("失败", u, type(e).__name__, flush=True)
                failures += 1
                if failures >= 3:
                    break
                time.sleep(4 * failures)
            if i % 100 == 0 or i < 5:
                print(i, len(symbols), round(time.time() - start, 2), flush=True)
            time.sleep(0.06)
    finally:
        cache.close()
        bs.logout()


if __name__ == "__main__":
    collect_factors(ROOT / "local/live.sqlite")
