"""交易所简称变更、巨潮立案等公开线索。保留日期精度，不推测盘中发布时间。"""

from collections import defaultdict
import re
import time
from datetime import date, timedelta
from .store import ROOT, connect, now, read, put
from .data import event_categories

SZ = "https://www.szse.cn/www/market/stock/changename/index.html"
CN = "https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search"


def alert_days(events, ids):
    alerts = defaultdict(set)
    for e in events:
        if e["uid"] not in ids or not any(
            w in e["title"] for w in ("立案告知书", "退市风险警示", "无法表示意见")
        ):
            continue
        day = date.fromisoformat(e["day"])
        alerts[e["uid"]].update(str(day + timedelta(days=i)) for i in range(1, 31))
    return alerts


def names(db, records):
    count = 0
    if not records:
        raise ValueError("缺少简称变更记录")
    with db:
        for r in records:
            uid = "sz" + r["证券代码"]
            if not re.fullmatch(r"sz(?:00|30)\d{4}", uid):
                continue
            before, after = r["变更前简称"].strip(), r["变更后简称"].strip()
            day = str(r["变更日期"])[:10]

            def risk(name):
                return bool(re.search(r"ST|退市|退$", name.upper()))

            if not (risk(before) or risk(after)):
                continue
            count += put(
                db,
                "event",
                uid,
                day,
                dict(
                    title=f"简称变更 {before} → {after}",
                    category="风险简称",
                    topics=["风险警示"],
                    phase="实施",
                    state="待复核",
                    url=SZ,
                    risk_name=risk(after),
                    precision="生效日期",
                ),
                "深交所简称变更",
                tag="shortname",
            )
    return count


def notices(db, records, ids, start, end, source):
    count = 0
    with db:
        for r in records:
            code = str(r["代码"])
            uid = ids.get(code)
            if not uid:
                continue
            d = str(r.get("公告时间", r.get("公告日期")))[:10]
            date.fromisoformat(d)
            if not start <= d <= end:
                raise ValueError("公告超出日期")
            title = re.sub(r"</?em>", "", r["公告标题"]).strip()
            url = r.get("公告链接", r.get("网址", "")).replace(
                "http://www.cninfo.com.cn/", "https://www.cninfo.com.cn/"
            )
            if not title or not url.startswith(
                ("https://www.cninfo.com.cn/", "https://data.eastmoney.com/")
            ):
                raise ValueError("公告缺少正文入口")
            phase = (
                "实施"
                if any(w in title for w in ("实施", "完成", "结果", "收到"))
                else "计划"
                if "计划" in title
                else "待核"
            )
            count += put(
                db,
                "event",
                uid,
                d,
                dict(
                    title=title,
                    category=r.get("公告类型", "信息披露"),
                    topics=event_categories(title),
                    url=url,
                    state="待复核",
                    phase=phase,
                    precision="公告日期",
                ),
                source,
                tag=url,
            )
    return count


def segments(start, end):
    mid = start + (end - start) // 2
    return [(start, mid), (mid + timedelta(days=1), end)]


def covered(batches, key, start, end):
    cursor = date.fromisoformat(start)
    for a, b in sorted(
        (r["start"], r["day"])
        for r in batches
        if r["keyword"] == key and r["rows"] < 3000
    ):
        if date.fromisoformat(a) > cursor:
            break
        cursor = max(cursor, date.fromisoformat(b) + timedelta(days=1))
    return cursor > date.fromisoformat(end)


def collect(db, *, delisting_only=False):
    import akshare as ak

    ids = {
        r["uid"][2:]: r["uid"] for r in read(db, "listing", now()) if r["type"] == "1"
    }
    ids.update(
        {
            r["uid"][2:]: r["uid"]
            for r in read(db, "meta", now())
            if r["kind"] == "stock"
        }
    )
    tasks = {r["tag"]: r for r in read(db, "notice_batch", now())}
    jobs = []
    for key in (
        ("退市整理期",)
        if delisting_only
        else (
            "立案告知书",
            "退市风险警示",
            "无法表示意见",
            "业绩预告修正",
            "减持计划",
        )
    ):
        for year in [*range(2019, date.fromisoformat(now()[:10]).year + 1), 2018]:
            if delisting_only and year < 2022:
                continue
            jobs.append((key, f"{year}-01-01", min(now()[:10], f"{year}-12-31")))
    failed = 0
    while jobs:
        key, start, end = jobs.pop(0)
        tag = f"{key}-{start}-{end}"
        if start > end:
            continue
        if covered(tasks.values(), key, start, end):
            continue
        if (
            key == "减持计划"
            and start[:4] == end[:4]
            and (date.fromisoformat(end) - date.fromisoformat(start)).days > 100
        ):
            jobs[:0] = [
                (key, str(a), str(b))
                for a, b in segments(date.fromisoformat(start), date.fromisoformat(end))
            ]
            continue
        try:
            df = ak.stock_zh_a_disclosure_report_cninfo(
                symbol="",
                keyword=key,
                start_date=start.replace("-", ""),
                end_date=end.replace("-", ""),
            )
            if df.empty:
                raise ValueError("空公告")
            distinct = df.drop_duplicates(subset=["代码", "公告链接"])
            if len(df) >= 3000 or len(distinct) < len(df) * 0.98:
                if start == end:
                    raise ValueError("单日查询重复过多")
                jobs[:0] = [
                    (key, str(a), str(b))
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
                    "notice_batch",
                    "CN",
                    end,
                    dict(
                        rows=len(df),
                        distinct=len(distinct),
                        added=n,
                        start=start,
                        keyword=key,
                    ),
                    "巨潮关键词检索",
                    tag=tag,
                )
            print(tag, len(df), n, flush=True)
            failed = 0
        except Exception as e:
            print(tag, type(e).__name__, str(e)[:80], flush=True)
            with db:
                db.execute(
                    "insert into attempts values(NULL,?,?,?)",
                    (now(), "巨潮 " + tag, type(e).__name__),
                )
            if (
                type(e).__name__ in ("JSONDecodeError", "ChunkedEncodingError")
                and (date.fromisoformat(end) - date.fromisoformat(start)).days > 31
                and failed < 2
            ):
                jobs[:0] = [
                    (key, str(a), str(b))
                    for a, b in segments(
                        date.fromisoformat(start), date.fromisoformat(end)
                    )
                ]
                time.sleep(3)
            failed += 1
            if failed >= 3:
                raise
        time.sleep(1)


if __name__ == "__main__":
    import akshare as ak

    db = connect(ROOT / "local/live.sqlite")
    try:
        print(
            "简称变更",
            names(
                db, ak.stock_info_sz_change_name(symbol="简称变更").to_dict("records")
            ),
            flush=True,
        )
        collect(db)
    finally:
        db.close()
