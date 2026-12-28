"""只记录沪市五只对照 ETF 的年度分配，核对因子及到账时间。"""

from datetime import date
import time
from .sh_panel import FUNDS
from .store import connect, ROOT, now, put, read


def collect(db, years=("2016", "2017", "2018"), funds=FUNDS):
    import akshare as ak

    done = {r["uid"] for r in read(db, "sh_fund_batch", now())}
    for year in years:
        if year in done:
            continue
        df = ak.fund_fh_em(year=year, fund_type="指数型-股票")
        if df.empty:
            raise ValueError("基金分配为空")
        with db:
            n = 0
            for r in df.to_dict("records"):
                u = "sh" + str(r["基金代码"])
                if u not in funds:
                    continue
                d, p = str(r["除息日期"])[:10], str(r["分红发放日"])[:10]
                if (
                    date.fromisoformat(p) < date.fromisoformat(d)
                    or d[:4] != year
                    or not float(r["分红"]) > 0
                ):
                    raise ValueError("待核对派息")
                n += put(
                    db,
                    "distribution",
                    u,
                    d,
                    dict(value=float(r["分红"]), pay=p, label="现金"),
                    "天天基金年度分配",
                    tag="股票分红",
                )
            put(
                db,
                "sh_fund_batch",
                year,
                year + "-01-01",
                dict(rows=len(df), added=n),
                "天天基金年度分配",
            )
        print(year, len(df), n, flush=True)
        time.sleep(1)


if __name__ == "__main__":
    db = connect(ROOT / "local/live.sqlite")
    try:
        collect(db)
    finally:
        db.close()
