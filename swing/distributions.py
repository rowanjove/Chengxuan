"""年度基金现金分配与折算，作为复权交叉核验，不自动写入真实账户。"""

from .store import read, put, now, connect, ROOT, config
import math
import time


def update(db, ak, start):
    labels = {
        r["uid"][2:]: r
        for r in read(db, "category", now())
        if r["category"] in ("指数型-股票", "指数型-海外股票")
    }
    if not labels:
        raise ValueError("缺基金分类")
    today = now()[:10]
    done = {
        (r["uid"], r["tag"])
        for r in read(db, "distribution_batch", now())
        if r["seen"][:10] == today or r["uid"] < today[:4]
    }
    for year in range(int(today[:4]), int(start[:4]) - 1, -1):
        for tag, fn, field, key, kind in [
            ("折算", ak.fund_cf_em, "拆分折算日", "拆分折算", ""),
            ("股票分红", ak.fund_fh_em, "除息日期", "分红", "指数型-股票"),
            ("海外分红", ak.fund_fh_em, "除息日期", "分红", "指数型-海外股票"),
        ]:
            if (str(year), tag) in done:
                continue
            for attempt in range(2):
                try:
                    df = fn(year=str(year), fund_type=kind)
                    if not {"基金代码", field, key} <= set(df):
                        raise ValueError("字段漂移")
                    break
                except Exception as exc:
                    df = None
                    print(year, tag, type(exc).__name__, flush=True)
                    time.sleep(2 * (attempt + 1))
            if df is None:
                continue
            n = 0
            with db:
                for r in df.to_dict("records"):
                    label = labels.get(r["基金代码"])
                    if not label:
                        continue
                    day = str(r[field])[:10]
                    if (
                        not day.startswith(str(year))
                        or not math.isfinite(r[key])
                        or r[key] <= 0
                    ):
                        continue
                    put(
                        db,
                        "distribution",
                        label["uid"],
                        day,
                        dict(
                            value=float(r[key]),
                            pay=str(r.get("分红发放日", ""))[:10],
                            label=r.get("拆分类型", "现金"),
                        ),
                        "天天基金年度分配",
                        tag=tag,
                    )
                    n += 1
                put(
                    db,
                    "distribution_batch",
                    str(year),
                    str(year) + "-01-01",
                    dict(total=len(df), matched=n),
                    "天天基金年度分配",
                    tag=tag,
                )
            print(year, tag, len(df), n, flush=True)
            time.sleep(0.8)


if __name__ == "__main__":
    import akshare as ak

    db = connect(ROOT / "local/live.sqlite")
    update(db, ak, config()["history_start"])
    db.close()
