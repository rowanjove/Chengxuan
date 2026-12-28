"""基金分类和场外快照。类型只用于缩小范围，不授权交易。"""

from collections import Counter
import math
import re
from .store import read, put, now


def catalog(db, names, nav, *, sh_only=False):
    from .quotes import symbol

    today = now()[:10]
    etfs = {
        r["uid"][2:]: r["uid"] for r in read(db, "meta", now()) if r["kind"] == "etf"
    }
    labels = {}
    summary = Counter()
    with db:
        for r in names:
            code, name, kind = r["基金代码"], r["基金简称"], r["基金类型"]
            if sh_only and not symbol(etfs.get(code, ""), name):
                continue
            if code in etfs:
                u = etfs[code]
                group = {"指数型-股票": "ETF", "指数型-海外股票": "跨境ETF"}.get(
                    kind, "其他ETF"
                )
            elif (
                kind in ("指数型-股票", "指数型-海外股票")
                and re.search(r"C(?:类|份额|[(（]人民币[）)])?$", name)
                and "美元" not in name
            ):
                u = "of" + code
                group = "场外"
            else:
                continue
            labels[code] = u
            summary[group] += 1
            put(
                db,
                "category",
                u,
                today,
                dict(name=name, category=kind, board=group),
                "天天基金分类",
            )
        if not labels:
            raise ValueError("基金类型字段漂移")
        if sh_only:
            return summary
        fields = sorted(
            k for k in nav[0] if re.fullmatch(r"\d{4}-\d\d-\d\d-单位净值", k)
        )
        if not fields:
            raise ValueError("净值字段漂移")
        for r in nav:
            u = labels.get(r["基金代码"], "")
            if not u.startswith("of"):
                continue
            for key in fields:
                try:
                    value = float(r[key])
                except (ValueError, TypeError):
                    continue
                if key[:10] > today or not math.isfinite(value) or value <= 0:
                    continue
                daily = {}
                if key == fields[-1]:
                    if len(fields) >= 2:
                        daily["previous"] = fields[-2][:10]
                    try:
                        growth = float(r["日增长率"])
                        if math.isfinite(growth) and growth > -100:
                            daily["growth"] = growth
                    except (TypeError, ValueError):
                        pass
                elif db.execute(
                    "select 1 from facts where kind='fundsnap' and uid=? and day=?",
                    (u, key[:10]),
                ).fetchone():
                    continue
                put(
                    db,
                    "fundsnap",
                    u,
                    key[:10],
                    dict(close=value, **daily),
                    "天天基金净值快照",
                )
                summary["净值行"] += 1
    return summary


def refresh(db, ak, *, sh_only=False):
    return catalog(
        db,
        ak.fund_name_em().to_dict("records"),
        [] if sh_only else ak.fund_open_nav_em().to_dict("records"),
        sh_only=sh_only,
    )


def save_limits(db, pool, funds, today):
    codes = set(pool) | {
        r["uid"] for r in read(db, "category", now()) if r["board"] == "场外"
    }
    with db:
        for f in funds:
            u = "of" + str(f["基金代码"])
            if u in codes:
                put(
                    db,
                    "limit",
                    u,
                    today,
                    dict(
                        status=f["申购状态"],
                        redeem=f["赎回状态"],
                        minimum=f["购买起点"],
                        quota=f["日累计限定金额"],
                    ),
                    "天天基金·渠道待核",
                )


if __name__ == "__main__":
    import akshare as ak
    from .store import ROOT, connect

    db = connect(ROOT / "local/live.sqlite")
    print(refresh(db, ak), flush=True)
    save_limits(
        db, [], ak.fund_purchase_em().fillna("未知").to_dict("records"), now()[:10]
    )
    db.close()
