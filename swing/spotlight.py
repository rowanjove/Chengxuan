"""每日关注的独立记录。仅供观察，不写交易或前向研究流水。"""

from collections import Counter
from contextlib import closing, suppress
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import json
import math
import re
import sys
from statistics import correlation, StatisticsError
from datetime import timedelta
from . import journal, VERSION

from .entry import band
from .quotes import symbol
from .selection import Funds, nav_history
from .store import ROOT, connect, now, encode, atomic

LATEST = "output/live/每日关注.json"


def theme(r):
    if r["uid"].startswith("sh60"):
        sector = r.get("verified_sector")
        if not sector or sector in ("未知", "其他", "待核"):
            return r["uid"]
        return sector
    # 只在基金名称中识别指数。基金管理人名称不能作为行业标签。
    for key, words in (
        ("纳指", ("纳指", "纳斯达克")),
        ("沪深300", ("沪深300",)),
        ("中证500", ("中证500",)),
        ("上证50", ("上证50",)),
        ("标普500", ("标普500",)),
        ("保险", ("保险",)),
        ("银行", ("银行",)),
        ("券商", ("券商", "证券")),
        ("白酒", ("白酒",)),
        ("红利", ("红利",)),
        ("芯片", ("芯片", "半导体")),
    ):
        if any(w in r["name"] for w in words):
            return key
    return r["uid"]


def confirmed(r):
    return r.get("bar_ok") is True and (
        not r["uid"].startswith("sh60") or r.get("trade_ok") is True
    )


def qualified(r, session, minimum):
    u = r["uid"]
    if not symbol(u, r["name"]) or r.get("date") != session or r.get("state") == "暂停":
        return None
    reason = " / ".join([r.get("reason") or "", *r.get("gates", [])])
    if re.search(r"ST|退市|退$|^退", r["name"].upper()) or re.search(
        "停牌|破位冷却|量价或波动|冲突|风险线索|风险名称|当日公告待核|近期公告待复核|立案|退市|无量|数据滞后|除权待核|次日有权益事件|不在存续期|基准错时|交易状态 (?!正常)",
        reason,
    ):
        return None
    liq = r.get("liq") or r.get("liquidity") or 0
    if liq < minimum or not r.get("atr") or r.get("adjusted") is False:
        return None
    return liq, reason


def box_pick(r, session, minimum):
    b = r.get("box")
    ok = qualified(r, session, minimum) if b else None
    if not ok or re.search("溢价警示|ETF 范围未核|已有持仓|复权未核", ok[1]):
        return None
    liq, reason = ok
    u = r["uid"]
    stock = u.startswith("sh60")

    def px(v):
        return f"{v:.2f}" if stock else f"{v:.3f}"

    verified = confirmed(r)
    ready = b["ready"] and verified
    state = b["state"] if verified or not b["ready"] else "等数据核实"
    bounds = b["bounds"] if ready else None
    lower, upper = bounds or [b["low"], b["buy"]]
    risk = "长期横盘仍可能向下破位，跳空或跌停可能无法按保护价卖出。"
    if not stock:
        risk += "先核对净值、折溢价、跟踪指数与跨市场休市安排。"
    if not verified:
        risk = "日线或交易状态待核，暂不介入。" + risk
    return dict(
        uid=u,
        name=r["name"],
        kind="主板股票" if stock else "沪市 ETF",
        label="长期箱体",
        eligible=bool(ready),
        verified_sector=r.get("verified_sector"),
        date=session,
        price=px(r["price"]),
        liq=liq,
        box=b,
        phase=state,
        bounds=bounds,
        zone=f"{px(lower)} – {px(upper)}",
        stop=px(b["stop"]),
        why=f"长期区间 {px(b['low'])}–{px(b['high'])}，上下区域间穿越 {b['crosses']} 次。最近 20 天有 {b['inside']} 天收在区间内。现价位于从低到高的 {b['position']:.0%}。",
        rule="低位已回升。只看下一交易日开盘，超出区间、除权、封板、停牌或风险未核则跳过。"
        if ready
        else f"{state}。暂未开放买入观察，等底部两成内止跌回升、日线与状态核实后再看下一期开盘区间。",
        distance=f"从买区上限到保护线相差 {1 - b['stop'] / upper:.1%}，未含交易成本。",
        exit=f"收盘进入 {px(b['sell'])} – {px(b['high'])} 卖区或更高、收盘不高于 {px(b['stop'])}，或持满 60 个交易日，下一可交易开盘复核退出。持有期间沿用入选时的线，除权后换算。",
        risk=risk,
        detail=f"前 500 根复权收盘的 5%–95% 分位，最近 20 根单独检验。线性漂移为箱高的 {b['drift']:+.1%}，四段中位数极差占 {b['spread']:.1%}。5 日涨幅达 6% 或 20 日达 10% 排除。保护线低于下沿一成箱高。近 20 日成交额中位数 {liq / 1e8:.2f} 亿元。",
    )


def listed(r, session, minimum, atr_k=3):
    ok = qualified(r, session, minimum)
    if not ok or r.get("state") != "已确认" or "短周期未恢复" in ok[1]:
        return None
    liq, reason = ok
    u = r["uid"]
    stock = u.startswith("sh60")
    price, stop = r["price"], r["stop"]
    zone = band(price, stop, stock)
    if not zone:
        return None
    a = r["track"].startswith("A")
    if a and not (r.get("pivot") and r["pivot"] > price):
        return None
    if not a and not r.get("trendline"):
        return None

    def px(x, rounding=None):
        if rounding:
            x = Decimal(str(x)).quantize(
                Decimal("0.01" if stock else "0.001"), rounding=rounding
            )
        return f"{x:.2f}" if stock else f"{x:.3f}"

    why = (
        "处于近 120 日低位，最近一个交易日止跌回升。"
        if a
        else "20 日均线高于 60 日均线，两者都在 120 日均线上方。价格回调后回升。"
    )
    why += f"近 20 日成交额中位数 {liq / 1e8:.2f} 亿元。"
    exit_text = (
        f"收盘到达动态箱体上沿（当前 {px(r['pivot'], ROUND_CEILING)}）或持满 30 个交易日，复核退出。"
        if a
        else f"收盘跌破 120 日均线（当前约 {px(r['trendline'])}），或收盘触及跟踪线时复核退出。跟踪线按持有期最高价减 {atr_k:g} 倍平均真实波幅计算，只上移。"
    )
    risk = (
        "停牌、跌停或跳空可能使退出延后。公告和交易状态仍须复核。"
        if stock
        else "价格可能偏离净值，先核实折溢价、跟踪指数和申赎安排。"
    )
    if not stock and (
        r.get("board") == "跨境ETF"
        or re.search("港股|香港|恒生|纳指|纳斯达克|标普|日经|海外", r["name"])
    ):
        risk = "跨市场休市、汇率及溢价回落会放大损失。实时参考净值未核实前不介入。"
    eligible = confirmed(r)
    if not eligible:
        risk = "交易状态或日线待核，先不介入。" + risk
    spacing = (
        "从区间下限到上限，距初始保护线约 "
        + "–".join(f"{1 - stop / v:.1%}" for v in zone)
        + "。实际损失可能更大。"
    )
    return dict(
        distance=spacing if eligible else "日线或交易状态待核，不计入精选和开盘复盘。",
        uid=u,
        name=r["name"],
        kind="主板股票" if stock else "沪市 ETF",
        date=session,
        label="震荡回升" if a else "趋势回调",
        price=px(price),
        eligible=eligible,
        verified_sector=r.get("verified_sector"),
        zone=f"{px(zone[0])} – {px(zone[1])}" if eligible else "等数据核实",
        bounds=zone if eligible else None,
        stop=px(stop, ROUND_FLOOR),
        rule="仅看下一交易日开盘。区间外、除权、停牌、封板或有未核实风险时跳过。"
        if eligible
        else "等待核实日线和交易状态，暂不提供开盘区间。",
        why=why,
        exit=f"收盘不高于 {px(stop, ROUND_FLOOR)} 时触发保护退出。"
        + exit_text
        + "最早下一可交易时点处理。",
        risk=risk,
        detail=" · ".join(
            x
            for x in [
                r.get("why"),
                f"20 日平均真实波幅 {r['atr']:.4f}",
                "开盘下限取收盘与未取整保护价的中点向上取整，上限为收盘价",
                reason,
            ]
            if x
        ),
        liq=liq,
    )


def nav_pick(root, rows, session, online, skip):
    pool = []
    for u, m in rows.items():
        if (
            not m.get("date")
            or not m.get("price")
            or m.get("buy") != "开放申购"
            or m.get("sell") != "开放赎回"
        ):
            continue
        age = (date.fromisoformat(session) - date.fromisoformat(m["date"])).days
        if not 0 <= age <= 3 or not (
            (m.get("month") or 0) < 0 < (m.get("quarter") or 0)
        ):
            continue
        if not re.search(
            "沪深300|红利|中证500|上证50|纳指|纳斯达克|标普500", m["name"]
        ):
            continue
        pool.append(dict(m, uid=u))
    pool = [m for m in pool if theme(m) not in skip]
    for m in sorted(pool, key=lambda x: (x["share"] != "C", -x["month"], x["uid"]))[:3]:
        hist = nav_history(root, m["uid"], m, online)["rows"]
        series = [x[2] for x in hist if x[0] <= m["date"]][-20:]
        if len(series) < 20 or any(not math.isfinite(v) or v <= 0 for v in series):
            continue
        low = min(series)
        if abs(series[-1] - m["price"]) > 0.00005 or not any(
            x[0] == m["date"] for x in hist
        ):
            continue
        if m.get("quota") and m.get("minimum") and m["quota"] < m["minimum"]:
            continue
        return dict(
            uid=m["uid"],
            name=m["name"],
            date=m["date"],
            kind="场外基金",
            distance=f"最新净值距 20 期低点约 {1 - low / m['price']:.1%}。单次回升不足以判断反转。",
            label="上涨后回调",
            price=f"{m['price']:.4f}",
            why=f"近 3 月涨 {m['quarter']:.2f}%，近 1 月回落 {abs(m['month']):.2f}%。公开快照显示正常开放申赎。",
            spark=[v[2] for v in hist if v[0] <= m["date"]][-30:],
            zone="等净值止跌",
            stop=f"{low:.4f}",
            rule=f"下次披露的净值高于 {m['price']:.4f} 且申赎仍开放，再复核。申购按未知净值确认，无法锁价。",
            exit=f"后续净值跌破观察时近 20 个净值日低点 {low:.4f}，或满 30 个净值日，复核是否赎回。先核对分红和赎回费。",
            risk="净值披露和到账会滞后，分红可能造成净值下跳。开放、限额和费用须以当日渠道为准。",
            detail="同类条件的历史净值检验未通过。只比较开放申赎的指数基金，优先 C 类，再按回调较小排序。",
        )
    return None


def similarity(a, b):
    dates = sorted(a.keys() & b.keys())[-60:]
    if len(dates) < 40:
        return None
    try:
        return correlation([a[d] for d in dates], [b[d] for d in dates])
    except StatisticsError:
        return None


def make(root, result, cache, stamp, minimum, online, atr_k=3, history=None):
    from .rangebox import rank

    session = result["session"]
    rows = result.get("scan", []) + result.get("rows", [])
    picks = []
    themes = set()
    cnt = Counter()
    series = []
    repeated = unknown = 0
    boxes = sorted(
        [b for r in rows if (b := box_pick(r, session, minimum))],
        key=lambda b: (bool(b["bounds"]), *rank(b["box"], b["liq"])),
        reverse=True,
    )
    classic = []
    for r in sorted(
        rows, key=lambda x: (-(x.get("liq") or x.get("liquidity") or 0), x["uid"])
    ):
        item = listed(r, session, minimum, atr_k)
        if item:
            classic.append(item)
    groups = {
        "box": boxes[:5],
        "swing": [i for i in classic if i["label"] == "震荡回升"][:5],
        "trend": [i for i in classic if i["label"] == "趋势回调"][:5],
    }
    for item in boxes + classic:
        if not item["eligible"]:
            continue
        if any(p["uid"] == item["uid"] for p in picks):
            continue
        k = item["kind"]
        if cnt[k] >= 2 or theme(item) in themes:
            continue
        if history:
            values = history(item["uid"])
            pairs = [similarity(values, other) for other in series]
            if any(v is not None and v >= 0.90 for v in pairs):
                repeated += 1
                continue
            if not values or None in pairs:
                unknown += 1
                item["risk"] = "与其他候选的走势重合度待核。" + item["risk"]
            series.append(values)
        picks.append(item)
        cnt[k] += 1
        themes.add(theme(item))
    picks.sort(key=lambda x: x["kind"] != "主板股票")
    nav = None
    valid_cache = (
        cache.get("at") and cache["at"] <= stamp and cache["at"][:10] >= session
    )
    if valid_cache:
        nav = nav_pick(root, cache["rows"], session, online, themes)
    if nav:
        picks.append(nav)
    groups["nav"] = [nav] if nav else []
    notes = [] if valid_cache else ["基金资料未更新，暂缺场外观察"]
    pending = {v["uid"] for v in classic if not v["eligible"]}
    if pending:
        notes.append(f"{len(pending)} 只双轨候选待核，仅在策略页观察")
    for u in ["of270042", "of006479"]:
        m = cache["rows"].get(u, {})
        if valid_cache and m.get("buy") != "开放申购" and m.get("date"):
            quota = (
                f"（参考日限额 {m['quota']:g} 元）"
                if m.get("buy") == "限大额" and m.get("quota")
                else ""
            )
            notes.append(f"广发纳指100 {m['share']} 类 {m.get('buy', '待核')}{quota}")
    return dict(
        version=VERSION,
        qualification=1,
        session=session,
        next=result["next"],
        cut=result["cut"],
        run=result["run"],
        created=stamp,
        nav_at=cache["at"],
        picks=picks,
        groups=groups,
        box_count=len(boxes),
        box_hits=sum(bool(b["bounds"]) for b in boxes),
        scanned=len(rows),
        repeated=repeated,
        unmatched=unknown,
        triggered=sum(r["state"] == "已确认" for r in rows),
        notes=notes,
        forward=result.get("purpose") == "daily"
        and stamp[:10] == session
        and stamp[11:16] <= "21:00"
        and stamp <= session + "T21:00:00",
    )


def build(root=ROOT, online=True, include_funds=True):
    with closing(connect(root / "local/live.sqlite")) as db:
        row = db.execute("""select result,settings from runs where json_extract(settings,'$.sh_only')=1
        and json_extract(result,'$.purpose') in ('daily','late_view') and json_array_length(result,'$.errors')=0
        and (json_array_length(result,'$.scan')>0 or json_array_length(result,'$.rows')>0)
        order by cut desc,rowid desc limit 1""").fetchone()
    if not row:
        return None
    r = json.loads(row[0])
    cfg = json.loads(row[1])
    cache = Funds(root).data if include_funds else {"at": "", "rows": {}}
    with closing(connect(root / "local/live.sqlite")) as db:
        from .signals import frame

        def history(u):
            try:
                f = frame(
                    db,
                    u,
                    r["cut"],
                    r["wm"],
                    str(date.fromisoformat(r["session"]) - timedelta(days=150)),
                )
                v = f.loc[: r["session"], "c"].tail(61)
                return {
                    (d1, d2): b / a - 1
                    for (d1, a), (d2, b) in zip(v.items(), list(v.items())[1:])
                    if a > 0 and b > 0
                }
            except (KeyError, ValueError, ArithmeticError):
                return {}

        data = make(
            root, r, cache, now(), cfg["min_amount"], online, cfg["atr_k"], history
        )
        from .desk import local_rows

        extra = [
            i
            for group in data["groups"].values()
            for i in group
            if i not in data["picks"]
        ]
        for item in data["picks"] + extra:
            if item["uid"].startswith("sh"):
                item["spark"] = [
                    bar[2]
                    for bar in local_rows(db, item["uid"], r["cut"], r["wm"])
                    if bar[0] <= item["date"]
                ][-30:]
    stamp = now()
    data["created"] = stamp
    data["forward"] = (
        data["forward"] and stamp <= r["session"] + "T" + cfg["cutoff"] + ":00"
    )
    with closing(connect(root / "local/live.sqlite")) as db:
        data["first_record"] = journal.record(root, db, data, r, cache)
    data["review"] = journal.summary(root)
    archive = root / "output/live/observations"
    archive.mkdir(parents=True, exist_ok=True)
    name = r["session"] + "-" + stamp.replace(":", "") + "-" + r["run"]
    path = archive / (name + ".json")
    with suppress(FileExistsError):
        with path.open("x", encoding="utf8") as f:
            f.write(encode(data))
    atomic(root / LATEST, encode(data))
    return data


def overview(root):
    try:
        data = json.loads((root / LATEST).read_text("utf8"))
    except (ValueError, OSError):
        return {}
    # 旧清单只在展示时隔离，绝不重写首份记录或从事后行情推断资格。
    if data.get("qualification") != 1:
        groups = data.setdefault("groups", {})
        for item in data["picks"]:
            if item["uid"].startswith("sh"):
                key = {"长期箱体": "box", "震荡回升": "swing"}.get(
                    item.get("label"), "trend"
                )
                group = groups.setdefault(key, [])
                if not any(p["uid"] == item["uid"] for p in group):
                    group.append(item)
        for group in groups.values():
            for item in group:
                if item["uid"].startswith("sh") and item.get("bounds"):
                    item.update(
                        bounds=None,
                        zone="旧版待核",
                        phase="旧版待核",
                        rule="旧版未区分核验资格，请更新盘后数据。",
                        distance="",
                    )
        data["picks"] = [p for p in data["picks"] if p["uid"].startswith("of")]
        data["box_hits"] = 0
        data.setdefault("notes", []).insert(
            0, "旧版场内清单仅保留在策略页，请更新盘后数据"
        )
        data["review"] = journal.summary(root)
    stamp = now()
    due = data["next"]
    data["expired"] = (
        due == "待核日历"
        or stamp[:10] > due
        or stamp[:10] == due
        and stamp[11:16] >= "09:30"
    )
    return data


if __name__ == "__main__":
    if not build(include_funds="--no-funds" not in sys.argv):
        raise SystemExit(1)
