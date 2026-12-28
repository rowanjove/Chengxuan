"""盘后公开数据适配。盘中自选报价由 quotes 单独读取，不传账户信息。"""

import math
import os
import time
import collections
import re
from datetime import timedelta, date
from .store import put, read, now

SEEDS = [
    ("sh600519", "贵州茅台", "沪主板", "白酒", "2001-08-27"),
    ("sz000001", "平安银行", "深主板", "银行", "1991-04-03"),
    ("sz300750", "宁德时代", "创业板", "电池", "2018-06-11"),
    ("sh688981", "中芯国际", "科创板", "芯片", "2020-07-16"),
    ("bj920001", "纬达光电", "北交所", "光学", "2022-12-27"),
    ("sh510300", "华泰柏瑞沪深300ETF", "ETF", "沪深300", "2012-05-28"),
    ("sh513500", "博时标普500ETF", "跨境ETF", "标普500", "2014-01-15"),
    ("of012870", "易方达纳指100联接C", "场外", "纳指100", "2021-07-23"),
    ("of005658", "华夏沪深300联接C", "场外", "沪深300", "2018-01-22"),
]
BOARDS = ["沪主板", "深主板", "创业板", "科创板", "北交所"]
EVENTS = {
    "财报": ["年度报告", "季度报告", "半年度报告"],
    "业绩预告": ["业绩预告", "业绩快报"],
    "更正": ["更正", "修正", "补充公告"],
    "审计": ["审计报告", "非标", "保留意见", "无法表示意见"],
    "退市": ["终止上市", "退市", "风险警示"],
    "立案": ["立案", "调查通知"],
    "解禁": ["解除限售", "上市流通"],
    "减持": ["减持"],
}


def event_categories(title):
    return [key for key, words in EVENTS.items() if any(w in title for w in words)] or [
        "其他"
    ]


def meta(uid, name, board, sector, start):
    kind = "stock" if board in BOARDS else ("otc" if board == "场外" else "etf")
    return dict(
        code=uid,
        name=name,
        board=board,
        sector=sector,
        listed=start,
        kind=kind,
        asset=uid if kind == "stock" else sector,
        group=sector,
        fx="USD未核对" if sector in ["标普500", "纳指100"] else "CNY",
    )


def valid_bar(b, nav=False):
    fields = ["close"] if nav else ["open", "high", "low", "close", "volume", "amount"]
    if any(k not in b for k in fields):
        raise ValueError("字段漂移")
    if (
        any(not math.isfinite(float(b[k])) or float(b[k]) < 0 for k in fields)
        or b["close"] <= 0
    ):
        raise ValueError("行情数值异常")
    if not nav and not (
        0
        < b["low"]
        <= min(b["open"], b["close"])
        <= max(b["open"], b["close"])
        <= b["high"]
    ):
        raise ValueError("OHLC 异常")
    return b


def fetch_history(ak, m, start, end, *, allow_empty_etf=False):
    uid = m["code"]
    nav = m["kind"] == "otc"
    if nav:
        df = ak.fund_open_fund_info_em(symbol=uid[2:]).rename(
            columns={"净值日期": "date", "单位净值": "close", "日增长率": "growth"}
        )
    elif m["kind"] == "etf":
        df = ak.fund_etf_hist_sina(symbol=uid)
        if allow_empty_etf and df.empty and len(df.index) == 0:
            return []
    else:
        df = ak.stock_zh_a_hist_sina(
            symbol=uid, start_date=start.replace("-", ""), end_date=end.replace("-", "")
        )
    cols = (
        ["close", "growth"]
        if nav
        else ["open", "high", "low", "close", "volume", "amount"]
    )
    if not set(["date"] + cols) <= set(df):
        raise ValueError("字段漂移")
    bars = []
    for r in df.to_dict("records"):
        d = str(r["date"])[:10]
        if start <= d <= end:
            b = {k: float(r[k]) for k in cols}
            if nav and not math.isfinite(b["growth"]):
                b.pop("growth")
            bars.append((d, valid_bar(b, nav)))
    if not bars:
        raise ValueError("空行情")
    return bars


def factors(ak, m):
    df = ak.stock_zh_a_hist_sina(symbol=m["code"], adjust="qfq-factor")
    out = []
    for r in df.to_dict("records"):
        s = float(r.get("s", r.get("qfq_factor")))
        u = float(r.get("u", 0))
        if not math.isfinite(s + u) or s <= 0:
            raise ValueError("复权因子异常")
        out.append((str(r["date"])[:10], dict(s=s, u=u)))
    if not out:
        raise ValueError("无复权依据")
    return sorted(out)


def is_live(db, root):
    filename = next(
        (row[2] for row in db.execute("pragma database_list") if row[1] == "main"), ""
    )
    try:
        return bool(filename) and os.path.samefile(filename, root / "local/live.sqlite")
    except OSError:
        return False


def collect(db, cfg, full=False, *, sh_only=False):
    from .quotes import symbol
    import akshare as ak

    clock = now()
    today = clock[:10]
    errors = []
    stats = collections.defaultdict(collections.Counter)

    def attempt(label, fn):
        for trial in range(2):
            try:
                result = fn()
                with db:
                    db.execute(
                        "insert into attempts values(NULL,?,?,?)",
                        (now(), label, "成功"),
                    )
                return result
            except Exception as ex:
                detail = (
                    str(ex)
                    if type(ex) is ValueError
                    and str(ex)
                    in ["字段漂移", "空行情", "OHLC 异常", "无复权依据", "行情数值异常"]
                    else type(ex).__name__
                )
                if "RateLimit" in detail or trial:
                    break
                time.sleep(1.5)
        errors.append(label + " · " + detail)
        with db:
            db.execute(
                "insert into attempts values(NULL,?,?,?)", (now(), label, detail)
            )

    cal = attempt(
        "交易日历",
        lambda: [str(d)[:10] for d in ak.calendar_trade_date_hist_sina()["trade_date"]],
    )
    if cal:
        with db:
            put(db, "calendar", "CN", today, dict(days=cal), "新浪")
    else:
        cache = read(db, "calendar", now())
        cal = cache[-1]["days"] if cache else []
    if (
        not cal
        or today > cal[-1]
        and (date.fromisoformat(today) - date.fromisoformat(cal[-1])).days > 3
    ):
        return ["日历不覆盖今天"], {}
    day = max(d for d in cal if d < today or (d == today and clock[11:16] >= "15:10"))
    with db:
        for row in SEEDS:
            if sh_only and not symbol(row[0]):
                continue
            if not read(db, "meta", now(), row[0]):
                put(db, "meta", row[0], row[-1], meta(*row), "样本映射·待核对")
    if full:
        universe(db, ak, attempt, today, sh_only=sh_only)
    pool = {r["uid"]: r for r in read(db, "meta", now())}
    if sh_only:
        pool = {
            u: m
            for u, m in pool.items()
            if symbol(u, m["name"]) and m["kind"] in ("stock", "etf")
        }
    funds = (
        None
        if sh_only
        else attempt(
            "限购",
            lambda: ak.fund_purchase_em()[
                ["基金代码", "申购状态", "赎回状态", "购买起点", "日累计限定金额"]
            ]
            .fillna("未知")
            .to_dict("records"),
        )
    )
    from .catalog import refresh, save_limits

    if full:
        attempt("基金类别和净值", lambda: refresh(db, ak, sh_only=sh_only))
    if funds:
        save_limits(db, pool, funds, today)
    notices = attempt(
        "公告",
        lambda: ak.stock_notice_report(date=day.replace("-", ""))[
            ["代码", "公告标题", "公告类型", "公告日期", "网址"]
        ].to_dict("records"),
    )
    if notices:
        ids = {m["code"][2:]: u for u, m in pool.items() if m["kind"] == "stock"}
        with db:
            for a in notices:
                if str(a["代码"]) in ids:
                    title = a["公告标题"]
                    put(
                        db,
                        "event",
                        ids[str(a["代码"])],
                        str(a["公告日期"])[:10],
                        dict(
                            title=title,
                            category=a["公告类型"],
                            topics=event_categories(title),
                            url=a["网址"],
                            state="待复核",
                            phase="实施"
                            if any(w in title for w in ["实施", "完成", "结果"])
                            else "计划"
                            if "计划" in title
                            else "待核",
                        ),
                        "东财公告·标题",
                        tag=a["网址"],
                    )
    if full and (today not in cal or clock[11:16] >= "15:10"):
        for etf in [True, False]:

            def batch():
                df = (
                    ak.fund_etf_category_sina(symbol="ETF基金")
                    if etf
                    else ak.stock_zh_a_spot_sina()
                )
                return df[
                    [
                        "代码",
                        "今开",
                        "最高",
                        "最低",
                        "最新价",
                        "成交量",
                        "成交额",
                        "昨收",
                    ]
                ].to_dict("records")

            snap = attempt("批量ETF" if etf else "批量股票", batch)
            with db:
                for r in snap or []:
                    uid = r["代码"]
                    if uid not in pool:
                        continue
                    try:
                        b = valid_bar(
                            {
                                k: float(r[c])
                                for k, c in zip(
                                    [
                                        "open",
                                        "high",
                                        "low",
                                        "close",
                                        "volume",
                                        "amount",
                                        "prev",
                                    ],
                                    [
                                        "今开",
                                        "最高",
                                        "最低",
                                        "最新价",
                                        "成交量",
                                        "成交额",
                                        "昨收",
                                    ],
                                )
                            }
                        )
                    except (ValueError, TypeError):
                        continue
                    put(db, "spot", uid, day, b, "新浪快照·日期按日历推定")
                    if (
                        b["volume"]
                        and not db.execute(
                            "select 1 from facts where kind='bar' and uid=? and day=?",
                            (uid, day),
                        ).fetchone()
                    ):
                        put(db, "bar", uid, day, b, "新浪批量·日期推定")
    counts = dict(
        db.execute(
            "select uid,count(distinct day) from facts where kind='bar' group by uid"
        )
    )
    fill = cfg["backfill_batch"]
    bulk = {r["uid"]: r for r in read(db, "history", now())}
    adjusted = {r["uid"] for r in read(db, "adjustment", now())}
    checked = {r["uid"]: r["day"] for r in read(db, "checked", now())}
    # 优先自选，其他按板块轮询，失败过的产品排到未尝试产品后。
    tried = {
        row[0][3:]
        for row in db.execute(
            "select distinct task from attempts where task like '日线 %'"
        )
    }
    queues = collections.defaultdict(list)
    for u, m in pool.items():
        if u not in cfg["watch"]:
            queues[m["board"]].append(u)
    for seq in queues.values():
        seq.sort(key=lambda u: (u in tried, u))
    from itertools import zip_longest

    order = [u for u in cfg["watch"] if u in pool] + [
        u for group in zip_longest(*queues.values()) for u in group if u
    ]
    for uid in order:
        m = pool[uid]
        if m.get("end", "9999") < day:
            continue
        st = stats[m["board"]]
        st["应采"] += 1
        if uid in bulk and uid not in cfg["watch"]:
            if (
                bulk[uid]["last"] >= day
                or db.execute(
                    "select 1 from facts where kind='bar' and uid=? and day=?",
                    (uid, day),
                ).fetchone()
            ):
                st["实采"] += 1
                continue
            if (
                not full
                or fill <= 0
                or (
                    day in cal
                    and bulk[uid]["last"] < day
                    and not db.execute(
                        "select 1 from facts where kind='spot' and uid=? and day=?",
                        (uid, day),
                    ).fetchone()
                )
            ):
                st["跳过"] += 1
                continue
            counts[uid] = 0
        if (
            uid not in cfg["watch"]
            and uid not in bulk
            and (uid in adjusted or checked.get(uid) == day)
            and db.execute(
                "select 1 from facts where kind='bar' and uid=? and day=?", (uid, day)
            ).fetchone()
        ):
            st["实采"] += 1
            continue
        if uid not in cfg["watch"] and (
            not full or (counts.get(uid, 0) < 250 and fill <= 0)
        ):
            st["跳过"] += 1
            continue
        if (
            uid not in cfg["watch"]
            and counts.get(uid, 0) >= 250
            and db.execute(
                "select 1 from facts where kind='bar' and uid=? and day=?", (uid, day)
            ).fetchone()
        ):
            st["实采"] += 1
            continue
        if uid not in cfg["watch"] and counts.get(uid, 0) < 250:
            fill -= 1
        if not re.fullmatch("(sh|sz|bj|of)[0-9]{6}", m["code"]):
            st["失败"] += 1
            continue
        last = db.execute(
            "select max(day) from facts where kind='bar' and uid=? and source not like '%批量%'",
            (uid,),
        ).fetchone()[0]
        if uid in bulk and uid not in cfg["watch"]:
            last = max(last or "", bulk[uid]["last"])
        start = (
            cfg["history_start"]
            if not last
            else str(date.fromisoformat(last) - timedelta(days=8))
        )
        ok = True
        if not last or last < day or m["kind"] == "otc":
            bars = attempt(
                "日线 " + uid,
                lambda: fetch_history(
                    ak,
                    m,
                    start,
                    day,
                    allow_empty_etf=uid not in cfg["watch"]
                    and uid not in bulk
                    and counts.get(uid, 0) < 251
                    and m.get("pending", False),
                ),
            )
            if bars == []:
                st["历史待补"] += 1
                continue
            if bars:
                with db:
                    for d, b in bars:
                        put(
                            db,
                            "bar",
                            uid,
                            d,
                            b,
                            "天天基金" if m["kind"] == "otc" else "新浪日线",
                        )
            else:
                ok = False
        if m["kind"] != "otc":
            fac = attempt("因子 " + uid, lambda: factors(ak, m))
            if fac:
                with db:
                    for d, b in fac:
                        put(db, "factor", uid, d, b, "新浪 qfq-factor")
                    if ok:
                        put(db, "checked", uid, day, dict(factor=True), "新浪")
            else:
                ok = False
        if m["kind"] == "stock" and uid in cfg["watch"]:
            div = attempt(
                "权益 " + uid,
                lambda: ak.stock_history_dividend_detail(symbol=m["code"][2:])[
                    ["公告日期", "送股", "转增", "派息", "进度", "除权除息日"]
                ].to_dict("records"),
            )
            with db:
                for a in div or []:
                    d = str(a["除权除息日"])[:10]
                    if a["进度"] == "实施" and len(d) == 10:
                        put(
                            db,
                            "action",
                            uid,
                            d,
                            dict(
                                cash=float(a["派息"]) / 10,
                                ratio=1 + (float(a["送股"]) + float(a["转增"])) / 10,
                                announced=str(a["公告日期"]),
                            ),
                            "新浪分红·每10股换算",
                        )
        st["实采" if ok else "失败"] += 1
    if sh_only and full and day == today:
        from .journal import refresh_due
        from .store import ROOT

        if is_live(db, ROOT):
            refresh_due(ROOT, db, ak, pool, cal, day)
        else:
            stats["复盘"]["非实库或路径不可核，跳过补采"] += 1
    supplements(db, ak, pool, cfg, day, attempt)
    with db:
        put(
            db,
            "health",
            "CN",
            today,
            dict(errors=errors, stats=stats, session=day),
            "采集器",
            tag=now(),
        )
    return errors, stats


def supplements(db, ak, pool, cfg, day, attempt):
    for u in cfg["watch"]:
        m = pool.get(u)
        if not m or m["kind"] != "etf":
            continue

        def load_nav():
            start = str(date.fromisoformat(day) - timedelta(days=16)).replace("-", "")
            nav = ak.fund_exchange_nav_hist_em(
                fund=m["code"][2:], start_date=start, end_date=day.replace("-", "")
            )
            if nav.empty:
                raise ValueError("空行情")
            with db:
                for r in nav.to_dict("records"):
                    d = str(r["净值日期"])[:10]
                    value = float(r["单位净值"])
                    if not math.isfinite(value) or value <= 0:
                        continue
                    put(
                        db,
                        "nav",
                        u,
                        d,
                        dict(
                            value=value,
                            basis="已披露净值",
                            currency="CNY",
                            verified=False,
                        ),
                        "天天基金·披露时刻未知",
                    )
                saved = read(db, "nav", now(), u)
                bars = read(db, "bar", now(), u)
                if bars and saved:
                    last = bars[-1]
                    v = saved[-1]
                    put(
                        db,
                        "premium_snapshot",
                        u,
                        last["day"],
                        dict(
                            price=last["close"],
                            nav=v["value"],
                            nav_day=v["day"],
                            gap=last["close"] / v["value"] - 1,
                            verified=False,
                        ),
                        "异步价差·不可用于下单",
                    )

        attempt("场内净值 " + u, load_nav)
        if (
            m["board"] == "ETF"
            and not db.execute(
                "select 1 from facts where kind='lookthrough' and uid=? and day=?",
                (u, day),
            ).fetchone()
        ):

            def load_basket():
                data = ak.fund_etf_holdings_tx(symbol=m["code"][2:])
                weights = {}
                for r in data.to_dict("records"):
                    market = {"101": "sh", "102": "sz", "104": "bj", "106": "bj"}.get(
                        str(r["市场代码"])
                    )
                    w = float(r["市值占比"]) / 100
                    if market and math.isfinite(w):
                        weights[market + r["证券代码"]] = w
                if not weights:
                    raise ValueError("空行情")
                with db:
                    put(
                        db,
                        "lookthrough",
                        u,
                        day,
                        dict(
                            weights=weights, coverage=sum(weights.values()), proxy=True
                        ),
                        "申赎篮子估算·非实际持仓",
                    )

            attempt("申赎篮子 " + u, load_basket)


def universe(db, ak, attempt, today, *, sh_only=False):
    from .quotes import symbol

    existing = {m["uid"]: m for m in read(db, "meta", now())}
    for board, fn in [
        ("沪主板", ak.stock_info_sh_name_code),
        ("科创板", lambda: ak.stock_info_sh_name_code(symbol="科创板")),
        ("深主板", ak.stock_info_sz_name_code),
        ("北交所", ak.stock_info_bj_name_code),
        ("ETF", lambda: ak.fund_etf_category_sina(symbol="ETF基金")),
    ]:
        if sh_only and board in ("深主板", "北交所", "科创板"):
            continue

        def save():
            rows = fn().to_dict("records")
            if not rows:
                raise ValueError("空行情")
            with db:
                for r in rows:
                    if board == "ETF":
                        uid = r["代码"]
                        name = r["名称"]
                        listed = today
                        b = "ETF"
                    elif board == "深主板":
                        uid = "sz" + r["A股代码"]
                        name = r["A股简称"]
                        listed = str(r["A股上市日期"])
                        b = "创业板" if r["板块"] == "创业板" else board
                    else:
                        uid = ("bj" if board == "北交所" else "sh") + r["证券代码"]
                        name = r["证券简称"]
                        listed = str(r["上市日期"])
                        b = board
                    if sh_only and not symbol(uid, name):
                        continue
                    if uid in {s[0] for s in SEEDS} or "存托" in name or "CDR" in name:
                        continue
                    if board == "ETF" or not re.fullmatch(r"\d{4}-\d\d-\d\d", listed):
                        listed = ""
                    old = existing.get(uid, {})
                    if (
                        old.get("verified")
                        and old.get("code") == uid
                        and old.get("name") == name
                        and old.get("board") == b
                    ):
                        continue
                    m = meta(uid, name, b, str(r.get("所属行业", "未知")), listed)
                    m["pending"] = True
                    put(
                        db,
                        "meta",
                        uid,
                        today,
                        m,
                        "新浪ETF待分类" if board == "ETF" else "交易所当前名册",
                    )

        attempt("名册 " + board, save)
