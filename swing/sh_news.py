"""补齐留出前 30 天至 2017 年末的沪市风险标题，空表单列。"""

import time
from datetime import date
from .disclosures import notices, segments
from .store import ROOT, put, read, connect, now

KEYS = ("立案告知书", "退市风险警示", "无法表示意见", "立案调查")


def collect(db, periods=None):
    import akshare as ak

    ids = {
        r["uid"][2:]: r["uid"]
        for r in read(db, "listing", now())
        if r["uid"].startswith("sh60") and r["type"] == "1"
    }
    done = {r["tag"] for r in read(db, "sh_notice_batch", now())}
    jobs = (
        list(periods)
        if periods is not None
        else [
            (k, "2015-12-01", "2017-12-31" if k != "立案调查" else "2018-12-31")
            for k in KEYS
        ]
    )
    while jobs:
        k, start, end = jobs.pop(0)
        tag = f"{k}-{start}-{end}"
        if tag in done:
            continue
        try:
            df = ak.stock_zh_a_disclosure_report_cninfo(
                symbol="",
                keyword=k,
                start_date=start.replace("-", ""),
                end_date=end.replace("-", ""),
            )
            if df.empty:
                raise ValueError("空响应待核")
            distinct = df.drop_duplicates(subset=["代码", "公告链接"])
            if len(df) >= 2800 or len(distinct) < 0.98 * len(df):
                if start == end:
                    raise ValueError("响应重复")
                jobs[:0] = [
                    (k, str(a), str(b))
                    for a, b in segments(
                        date.fromisoformat(start), date.fromisoformat(end)
                    )
                ]
                continue
            n = notices(
                db, distinct.to_dict("records"), ids, start, end, "巨潮·标题检索"
            )
            with db:
                put(
                    db,
                    "sh_notice_batch",
                    "SH",
                    end,
                    dict(
                        keyword=k,
                        start=start,
                        rows=len(df),
                        distinct=len(distinct),
                        added=n,
                    ),
                    "巨潮关键词检索",
                    tag=tag,
                )
            print(tag, len(df), n, flush=True)
        except Exception as e:
            print(tag, type(e).__name__, str(e)[:80], flush=True)
        finally:
            time.sleep(1)


if __name__ == "__main__":
    db = connect(ROOT / "local/live.sqlite")
    try:
        collect(db)
    finally:
        db.close()
