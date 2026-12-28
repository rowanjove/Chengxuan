"""沪市诊断样本的实施分配。按除权日复核参考前收，保留冲突。"""

import math
from datetime import date
import time
from .panel import recent_cohort, trading_days
from .held_actions import applicable, price_basis, with_basis
from .store import ROOT, read, now, connect, put


def parse(r):
    def per_share(k):
        v = r[k]
        return 0 if v is None or math.isnan(v) else float(v) / 10

    day = str(r["除权日"])
    if not "2023-01-01" <= day <= "2026-12-25":
        return
    date.fromisoformat(day)
    cash = per_share("派息比例")
    ratio = 1 + per_share("送股比例") + per_share("转增比例")
    if not math.isfinite(cash + ratio) or cash < 0 or ratio < 1:
        raise ValueError("权益数值错误")

    def payment(k):
        d = str(r[k])
        if d in ("None", "NaT", "nan", ""):
            return ""
        return date.fromisoformat(d).isoformat()

    pay = payment("派息日")
    if pay and pay < day:
        raise ValueError("派息早于除权")
    return day, dict(
        cash=cash,
        ratio=ratio,
        pay=pay,
        stock_day=payment("股份到账日"),
        announced=payment("实施方案公告日期"),
        description=str(r["实施方案分红说明"]),
    )


def collect(db):
    import akshare as ak

    ids = recent_cohort(read(db, "listing", now()))
    done = {r["uid"] for r in read(db, "sh_right_check", now())}
    bases = price_basis()
    for u in sorted(ids):
        if not u.startswith("sh") or u in done:
            continue
        try:
            df = ak.stock_dividend_cninfo(symbol=u[2:])
            if df.empty:
                print(u, "未返回明细", flush=True)
                continue
            history = trading_days(
                read(db, "status_history", now(), u),
                read(db, "trade", now(), u),
                "2022-01-01",
                "2026-12-25",
            )
            acts = {}
            for row in df.to_dict("records"):
                pair = parse(row)
                if pair:
                    d, a = pair
                    if d in acts and acts[d] != a:
                        raise ValueError("同日多项分配")
                    acts[d] = with_basis(u, d, a, bases)
            with db:
                for d, a in acts.items():
                    result = applicable(d, a, history)
                    put(db, "sh_right", u, d, dict(a, check=result), "巨潮实施分红")
                put(
                    db,
                    "sh_right_check",
                    u,
                    "2026-12-25",
                    dict(count=len(acts)),
                    "巨潮实施分红",
                )
            print(u, len(acts), flush=True)
        except Exception as e:
            print(u, type(e).__name__, str(e)[:80], flush=True)
        time.sleep(0.6)


if __name__ == "__main__":
    db = connect(ROOT / "local/live.sqlite")
    try:
        collect(db)
    finally:
        db.close()
