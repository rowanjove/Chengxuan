"""澄选 0.9 单假设迁移与场外净值研究。研究参数不传入主页。"""

from collections import Counter
from contextlib import closing
from hashlib import sha256
from statistics import median
from .trend_panel import START, BEGIN, END, FUNDS, universe
from .store import ROOT, read, connect, mark, now, encode, atomic, fingerprint
from .portfolio import prepare, run, equal_index
from .sh_study import settings, annual, gate, funds, fund, halted_cash, CHECKS
from .disclosures import alert_days
from .validation import compare_prefix, frozen_plan
from .attribution import closed
from .__main__ import study_folder
from .nav_study import evaluate as nav_evaluate

PLAN = "17d56fc17adb6ff4eed8a3f02094767cd33f6a530b640ec038886a1466988210"


def check(db, cut, wm):
    if sha256(frozen_plan("0.9").encode()).hexdigest() != PLAN:
        raise ValueError("预登记有变动")
    ids = universe(read(db, "listing", cut, wm=wm))
    status = {
        x["uid"]
        for x in read(db, "status_history", cut, wm=wm, until=START)
        if x["day"] == START and x["end"] == END and x["values"]
    }
    done = {
        (x["uid"], x["day"]) for x in read(db, "panel_div_check", cut, wm=wm, until=END)
    }
    missing = {(u, f"{y}-01-01") for u in ids for y in range(2009, 2012)} - done
    if len(ids) != 100 or missing or set(ids) - status:
        raise ValueError(
            f"队列 {len(ids)}，缺失状态 {len(set(ids) - status)}，缺失权益年度 {len(missing)}"
        )
    return ids


def inputs(db, cut, wm, ids, end):
    cfg = dict(settings(), history_start=START, early_sh=True)
    data = prepare(db, cfg, cut, wm, panel=ids, end=end, shallow=True)
    days, meta, table, signals = data[:4]
    first = next(i for i, d in enumerate(days) if d >= BEGIN)
    # 驰宏锌锗 2009 配股说明书。账户没有主动缴款指令，不把有偿认购当成送股。
    rights = table.get("sh600497")
    if rights and "2009-12-09" in days:
        day = "2009-12-09"
        ref = rights["trade"].get(day, {}).get("ref", 0)
        if abs(ref - 26.27) > 0.005 or day in rights["actions"]:
            raise ValueError("配股参考价或权益类型冲突")
        rights["actions"][day] = dict(ratio=1, cash=0, rights_skipped=True)
    for t in table.values():
        for d, action in list(t["actions"].items()):
            if BEGIN <= d <= end:
                halted_cash(t, days, d, action)
    events = [
        dict(e, title=e["title"].replace("立案调查", "立案告知书"))
        for e in read(db, "event", cut, wm=wm, until=end)
        if e["uid"] in ids and e["day"] >= "2008-12-01"
    ]
    alerts = alert_days(events, ids)
    frames = {u: fund(db, u, cfg, cut, wm, days, first, merge180=True) for u in FUNDS}
    frames["sh510180"][3]["halted"] = ["2009-05-19", "2009-05-20"]
    coverage = dict(
        start=days[first],
        end=days[-1],
        used=len(table),
        missing=sorted(set(ids) - set(table)),
        status=sum(v["status_days"] for v in data[7].values()),
        delisted=sum(meta[u]["end"] < "9999" for u in ids),
        events=len(events),
        alert_symbols=len(alerts),
        funds={u: v[3] for u, v in frames.items()},
        triggers=Counter(
            s[1] for j, group in signals.items() if j >= first for s in group
        ),
    )
    return cfg, data, first, alerts, frames, coverage


def evaluate(db, cut, wm, ids, end, prefix=False):
    cfg, data, first, alerts, frames, coverage = inputs(db, cut, wm, ids, end)
    if any(v["unknown"] for v in coverage["funds"].values()):
        raise ValueError("分红待核 " + encode(coverage["funds"]))
    days, meta, table, signals = data[:4]
    original = {
        day: [s for s in group if s[1] != "B 浅回调"] for day, group in signals.items()
    }
    base = (days, meta, table, original, *data[4:])
    stocks, etfs = {}, {}
    for name in (
        ("候选",)
        if prefix
        else ("双轨", "均线", "0.8区间", "原双倍成本", "原延迟一日", *CHECKS)
    ):
        candidate = name in CHECKS
        opt = dict(cfg, study_band=name == "0.8区间")
        v = "双轨" if name in ("候选", "0.8区间") else name.removeprefix("原")
        stocks[name] = annual(
            run(
                data if candidate else base,
                opt,
                v,
                first=first,
                strict=True,
                alerts=alerts,
            ),
            cfg["capital"],
        )
        etfs[name] = funds(frames, opt, days, v, FUNDS, study09=True, shallow=candidate)
    if not prefix:
        hold = dict(cfg, min_amount=0)
        stocks["持有"] = funds(frames, hold, days, "持有", ("sh510050",))
        etfs["持有"] = funds(frames, hold, days, "持有", FUNDS)
        eq = equal_index(days, table, data[5], cfg["capital"], first)
        stocks["等权毛指数"] = annual(dict(eq, orders=[], flags={}), cfg["capital"])
    for group in (stocks, etfs):
        for k, r in group.items():
            for e in r["orders"]:
                if e["side"] not in ("buy", "sell") or not e["qty"]:
                    continue
                if (
                    e["day"] <= e["signal"]
                    or k not in CHECKS
                    and e["track"] == "B 浅回调"
                ):
                    raise ValueError("前视或候选污染")
    return dict(stocks=stocks, etfs=etfs, coverage=coverage)


def explain(group):
    out = {}
    for name in ("候选", "双轨", "0.8区间", "双倍成本", "延迟一日"):
        r = group[name]
        trades = closed(r["orders"])
        pnl = sum(t["pnl"] for t in trades)
        top = sum(sorted([t["pnl"] for t in trades if t["pnl"] > 0], reverse=True)[:5])
        out[name] = dict(
            net_closed=float(pnl),
            without_best_five=float(pnl - top),
            explicit=sum(
                float(e["fee"]) for e in r["orders"] if e["side"] in ("buy", "sell")
            ),
            exit_counts=Counter(t["trigger"] for t in trades),
            flags=r.get("flags", {}),
            by_track={
                k: dict(
                    count=len(q),
                    profit=float(sum(t["pnl"] for t in q)),
                    median=float(median(t["ret"] for t in q)),
                )
                for k in sorted({t["track"] for t in trades})
                if (q := [t for t in trades if t["track"] == k])
            },
        )

    def keys(name):
        return {
            (e["uid"], e["signal"])
            for e in group[name]["orders"]
            if e["side"] == "buy" and e["qty"]
        }

    a, b = keys("候选"), keys("双轨")
    out["overlap"] = dict(
        common=len(a & b), candidate_only=len(a - b), base_only=len(b - a)
    )
    return out


def main():
    with closing(connect(ROOT / "local/live.sqlite")) as db:
        cut, wm = now(), mark(db)
        ids = check(db, cut, wm)
        full = evaluate(db, cut, wm, ids, END)
        short = evaluate(db, cut, wm, ids, "2010-12-31", True)
    summary = dict(
        cut=cut, wm=wm, plan=PLAN, build=fingerprint(), coverage=full["coverage"]
    )
    for name in ("stocks", "etfs"):
        group = full[name]
        summary[name] = dict(
            gate(group),
            prefix=compare_prefix(group["候选"], short[name]["候选"], "2010-12-31"),
            results={k: r["windows"] for k, r in group.items()},
            analysis=explain(group),
        )
    nav = nav_evaluate()
    dest = study_folder(ROOT / "output/live/trend-study", cut)
    atomic(dest / "records.json", encode(dict(full, ids=ids, nav=nav)))
    for period in nav["results"].values():
        for trial in period.values():
            for product in trial["products"].values():
                del product["trades"]
    summary["nav"] = nav
    atomic(dest / "summary.json", encode(summary))
    print(dest, flush=True)


if __name__ == "__main__":
    main()
