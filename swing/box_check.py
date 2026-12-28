"""补查箱体及双轨候选的日线和交易状态，未确认的只显示等待。"""

from .store import put, read, now
from .panel import compact
from .status import rows
from .daily import build
from .data import factors, fetch_history
from .spotlight import box_pick, listed
from .rangebox import rank


def confirm(db, cfg):
    import akshare as ak

    try:
        import baostock as bs
    except ImportError:
        bs = None  # 免安装包未附此可选历史源。已有交易状态仍由扫描器核对。

    stamp = now()
    preview = build(db, cfg, stamp)
    day = preview["session"]
    if day != stamp[:10] or preview["errors"]:
        return
    pool = {m["uid"]: m for m in read(db, "meta", stamp)}
    picks = [
        b
        for r in preview["scan"] + preview["rows"]
        if (b := box_pick(r, day, cfg["min_amount"]))
    ]
    ordered = sorted(
        picks,
        key=lambda p: (p["box"]["ready"], *rank(p["box"], p["liq"])),
        reverse=True,
    )[:5]
    # 补查双轨候选，避免新版本仅有箱体可以获得当日交易状态。
    seen = {p["uid"] for p in ordered}
    for prefix in ("sh60", "sh5"):
        candidates = [
            item
            for r in preview["scan"] + preview["rows"]
            if r["uid"].startswith(prefix)
            and r["uid"] not in seen
            and (item := listed(r, day, cfg["min_amount"], cfg["atr_k"]))
            and not item["eligible"]
        ]
        ordered.extend(
            sorted(candidates, key=lambda item: (-item["liq"], item["uid"]))[:2]
        )
    if not ordered:
        return
    logged = False
    try:
        stocks = [p["uid"] for p in ordered if p["uid"].startswith("sh60")]
        if stocks and bs is not None:
            try:
                logged = bs.login().error_code == "0"
            except Exception:
                print("状态接口暂不可用")
        for p in ordered:
            uid = p["uid"]
            if uid in stocks and logged:
                try:
                    raw = bs.query_history_k_data_plus(
                        "sh." + uid[2:],
                        "date,code,preclose,close,tradestatus,isST,adjustflag",
                        start_date=day,
                        end_date=day,
                        adjustflag="3",
                    )
                    _, ref, close, st, halt = compact(rows(raw), uid, day, day)[0]
                    with db:
                        put(
                            db,
                            "trade",
                            uid,
                            day,
                            dict(
                                ref=ref,
                                close=close,
                                status="ST" if st else "正常",
                                halt=bool(halt),
                            ),
                            "BaoStock 日线状态",
                        )
                except Exception as exc:
                    print(uid, "交易状态待核", type(exc).__name__)
            try:
                bars = fetch_history(ak, pool[uid], day, day)
                if len(bars) != 1 or bars[0][0] != day or bars[0][1]["volume"] <= 0:
                    continue
                fac = factors(ak, pool[uid])
                with db:
                    put(db, "bar", uid, day, bars[0][1], "新浪日线")
                    for d, v in fac:
                        put(db, "factor", uid, d, v, "新浪 qfq-factor")
                    put(db, "checked", uid, day, dict(factor=True), "新浪")
            except Exception as exc:
                print(uid, "日线待核", type(exc).__name__)
    finally:
        if logged:
            bs.logout()
