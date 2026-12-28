"""三级证据分开记载，成交记录与当日简称不等同于风险状态及官方限价。"""

import time
from datetime import date, timedelta
import csv
from io import StringIO
from .beijing import DAYS, historical
from .store import ROOT, read, put, connect, now, mark, atomic
from .signals import frame


def collect(db):
    import akshare as ak

    known = {(r["uid"], r["day"]) for r in read(db, "bj_ohlc", now())}
    for c, pair in DAYS.items():
        u = "bj" + c
        if all((u, d) in known for d in pair):
            continue
        try:
            start = date.fromisoformat(pair[0]) - timedelta(days=18)
            raw = ak.stock_zh_a_hist_sina(
                symbol=u,
                start_date=start.strftime("%Y%m%d"),
                end_date=pair[-1].replace("-", ""),
            )
            recs = raw.to_dict("records")
            with db:
                for i, r in enumerate(recs):
                    d = str(r["date"])
                    if d not in pair or not i:
                        continue
                    data = {
                        k: float(r[k])
                        for k in ("open", "close", "high", "low", "volume")
                    }
                    data.update(
                        previous=str(recs[i - 1]["date"]),
                        previous_close=float(recs[i - 1]["close"]),
                    )
                    put(db, "bj_ohlc", u, d, data, "新浪原价日线")
            print(c, len(recs), flush=True)
        except Exception as e:
            print(c, type(e).__name__, flush=True)
        time.sleep(0.8)


def export(db):
    cut = now()
    wm = mark(db)
    names = {(r["uid"], r["day"]): r for r in read(db, "bj_name", cut, wm=wm)}
    quotes = {(r["uid"], r["day"]): r for r in read(db, "bj_ohlc", cut, wm=wm)}
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(
        [
            "统一代码",
            "当时代码",
            "日期",
            "交易所两融简称",
            "新浪与本地开高低收",
            "成交量",
            "前一成交日收盘",
            "官方限价及风险状态",
        ]
    )
    for code, pair in DAYS.items():
        u = "bj" + code
        hist = frame(db, u, cut, wm, start="2024-01-01")
        for d in pair:
            name = names.get((u, d), {}).get("name", "未核")
            q = quotes.get((u, d))
            values = ["未核"] * 3
            if q and d in hist.index:
                row = hist.loc[d]
                prev = hist.loc[:d].iloc[-2]
                values = [
                    "一致"
                    if all(
                        abs(row[k] - q[k]) < 0.0001
                        for k in ("open", "high", "low", "close")
                    )
                    else "冲突",
                    "一致" if row.volume == q["volume"] else "冲突",
                    "一致"
                    if prev.name == q["previous"]
                    and abs(prev.close - q["previous_close"]) < 0.0001
                    else "冲突",
                ]
            writer.writerow(
                [u, historical(code, d), d, name, *values, "未取得直接字段"]
            )
    path = ROOT / "output/live/北交所交易核对.csv"
    atomic(path, "\ufeff" + output.getvalue())
    return path


if __name__ == "__main__":
    db = connect(ROOT / "local/live.sqlite")
    try:
        collect(db)
        print(export(db))
    finally:
        db.close()
