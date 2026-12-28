"""固定沪市队列和单项假设。仅回放，不生成买入建议。"""

from hashlib import sha256
import math
import pandas as pd
from .store import ROOT, atomic, config, connect, encode, fingerprint, mark, now, read
from .sh_panel import START, BEGIN, END, FUNDS, cohort
from .panel import recent_cohort
from .portfolio import prepare, run, equal_index
from .validation import intervals, assess, compare_prefix, frozen_plan
from .signals import frame
from .research import metrics, run_one, payment_dates
from .disclosures import alert_days
from .__main__ import study_folder

PLAN = "2f52f8e6046d461532870f9f71a3c59776e339a036be547cd5b6f891e7af4eb0"
CFG = "0185f25f4bc03674875381141c07ff7bc153f98793ed07a96c7ebfdb80bd0e75"
VARIANTS = ("双轨", "均线", "候选", "双倍成本", "延迟一日", "仅A", "仅B")
CHECKS = ("候选", "双倍成本", "延迟一日")


def frozen_config():
    cfg = config(ROOT / "docs")
    if sha256(encode(cfg).encode()).hexdigest() != CFG:
        raise ValueError("冻结方案或参数发生变化")
    return cfg


def settings():
    raw = frozen_plan("0.5") + "\n"
    if sha256(raw.encode()).hexdigest() != PLAN:
        raise ValueError("冻结方案或参数发生变化")
    return frozen_config()


def allow(track, ma60, ma120):
    return track.startswith("B") or (
        track.startswith("A")
        and math.isfinite(ma60)
        and math.isfinite(ma120)
        and ma60 >= ma120
    )


def selected(data, variant):
    if variant not in CHECKS + ("仅A", "仅B"):
        return data
    days, meta, table, signals, *rest = data

    def keep(j, v):
        if variant in ("仅A", "仅B"):
            return v[1].startswith(variant[-1])
        t = table[v[0]]
        i = t["index"][j]
        return i >= 0 and allow(v[1], t["ma60"][i], t["ma120"][i])

    return (
        days,
        meta,
        table,
        {j: [v for v in vs if keep(j, v)] for j, vs in signals.items()},
        *rest,
    )


def annual(r, capital):
    df = pd.DataFrame(r["curve"]).set_index("day")
    out = {"全期": metrics(df, r["orders"], capital)}
    for year in sorted({d[:4] for d in df.index}):
        part = df.loc[year + "-01-01" : year + "-12-31"]
        if len(part) < 2:
            continue
        sub = pd.concat([df.loc[df.index < part.index[0]].tail(1), part])
        ev = [e for e in r["orders"] if e["day"].startswith(year)]
        out[year] = metrics(sub, ev, sub.equity.iloc[0])
        out[year].update(days=len(part), start=part.index[0])
    r["windows"] = out
    return r


def fund(db, u, cfg, cut, wm, days, first, *, merge180=False):
    m = read(db, "meta", cut, u, wm)[-1]
    m = dict(m, listed=read(db, "history", cut, u, wm)[-1]["first"])
    f = frame(db, u, cut, wm, cfg["history_start"]).loc[: days[-1]]
    f = f.iloc[f.index.get_loc(days[first]) - 250 :]
    expected = days[first:]
    if merge180 and u == "sh510180":
        # 华安 2013-12-23 合并公告。停牌日不填价格，份额在第一根复牌行情入账。
        expected = [
            d
            for d in expected
            if d not in ("2009-05-19", "2009-05-20", "2013-12-19", "2013-12-20")
        ]
        if "2009-05-21" in f.index and "2009-05-18" in f.index:
            if (
                abs(f.loc["2009-05-21", "ref"] * 10 - f.loc["2009-05-18", "close"])
                > 1e-7
                or f.loc["2009-05-21", "ratio"] != 10
            ):
                raise ValueError("2009 年 180ETF 拆分与参考价不一致")
        if "2013-12-23" in f.index:
            if (
                abs(f.loc["2013-12-23", "ref"] - 4 * f.loc["2013-12-18", "close"])
                > 1e-7
            ):
                raise ValueError("合并比例与参考价不符")
            f.loc["2013-12-23", "ratio"] = 0.25
    if list(f.index[250:]) != expected:
        raise ValueError(u + " ETF 日历不齐")
    payouts = payment_dates(db, u, cut, wm)
    dist = {
        r["day"]: r["value"]
        for r in read(db, "distribution", cut, u, wm)
        if r["tag"] != "折算"
    }
    if merge180 and u == "sh510180":
        # 年度分配表以合并后单位列示，校对的是合并前每份现金。
        dist = {
            d: v * 10 / 4 if d < "2009-05-19" else v / 4 if d < "2013-12-20" else v
            for d, v in dist.items()
        }
    audit = {
        d: dict(cash=float(row.cash), paid=payouts.get(d), value=dist.get(d))
        for d, row in f.iloc[250:].iterrows()
        if row.cash or d in dist
    }
    missing = [
        d
        for d, x in audit.items()
        if not x["paid"] or abs(x["cash"] - (x["value"] or 0)) > 0.00001
    ]
    return m, f, payouts, dict(events=audit, unknown=missing)


def funds(frames, cfg, days, variant, ids=FUNDS, *, study09=False, shallow=False):
    sub = dict(cfg, capital=cfg["capital"] // len(ids))
    curves = []
    orders = []
    parts = {}
    for u in ids:
        m, f, payouts, _ = frames[u]
        c, logs = run_one(
            m,
            f,
            sub,
            "双轨" if variant == "候选" else variant,
            sessions=days,
            payouts=payouts,
            # 0.5 的均线过滤只用于原检验。0.8 只改变开盘区间。
            entry_filter=allow
            if variant in CHECKS and not cfg.get("study_band") and not study09
            else None,
            shallow=shallow,
        )
        for e in logs:
            if e["side"] == "buy":
                e["track"] = e["trigger"]
        if frames[u][3].get("halted"):
            c = c.reindex([d for d in days if c.index[0] <= d <= c.index[-1]]).ffill()
            c.index.name = "day"
        curves.append(c[["equity", "invested", "receivable"]])
        orders.extend(logs)
        parts[u] = metrics(c, logs, sub["capital"])
    df = sum(curves)
    if df.isna().any().any():
        raise ValueError("ETF 交易日期不齐")
    return annual(
        dict(
            orders=sorted(orders, key=lambda e: e["day"]),
            curve=df.reset_index().to_dict("records"),
            parts=parts,
            flags={},
        ),
        cfg["capital"],
    )


def gate(results):
    bases = ["双轨", "均线", "持有"]
    summary = {k: v["windows"]["全期"] for k, v in results.items()}
    tests = {k: assess(summary[k], [summary[b] for b in bases]) for k in CHECKS}
    ci = {k: intervals(results["候选"]["curve"], results[k]["curve"]) for k in bases}
    return dict(
        tests=tests,
        ci=ci,
        metrics_pass=all(t["样本"] for t in tests.values())
        and any(all(t[g] for t in tests.values()) for g in ("收益", "防守")),
    )


def halted_cash(t, days, d, r):
    if r["ratio"] != 1 or not r.get("pay") or r["cash"] <= 0 or d not in days:
        return
    j = days.index(d)
    if t["index"][j] >= 0 or not j:
        return
    state = t["trade"].get(d, {})
    prev = t["trade"].get(days[j - 1], {})
    if (
        not state.get("halt")
        or not prev
        or abs(prev["close"] - r["cash"] - state["ref"]) > 0.005001
    ):
        return
    if abs(state["close"] - state["ref"]) > 0.005001:
        return
    t["actions"][d] = dict(r, halt_ref=state["ref"])
    for i in range(j + 1, len(days)):
        k = t["index"][i]
        if k < 0:
            continue
        if (
            k
            and abs(
                t["close"][k - 1] * t["scale"][k - 1] / t["scale"][k] - state["ref"]
            )
            <= 0.005001
        ):
            t.setdefault("settled_scales", set()).add(days[i])
        break


def build(db, cut, wm, recent=False, end=END, prefix=False):
    cfg = settings()
    stock_list = read(db, "listing", cut, wm=wm)
    if recent:
        cfg["history_start"] = "2022-01-01"
        begin = "2023-02-01"
        ids = {u: b for u, b in recent_cohort(stock_list).items() if u.startswith("sh")}
    else:
        cfg["history_start"] = START
        begin = BEGIN
        ids = cohort(stock_list)
        expected = {
            (u, str(y) + "-01-01") for u in ids for y in range(2016, int(end[:4]) + 1)
        }
        done = {
            (r["uid"], r["day"])
            for r in read(db, "panel_div_check", cut, wm=wm, until=end)
        }
        status = {
            r[0]
            for r in db.execute(
                "select uid from facts where id<=? and seen<=? and kind='status_history' and day=? and json_extract(payload,'$.end')=?",
                (wm, cut, START, END),
            )
        }
        if len(ids) != 100 or expected - done or set(ids) - status:
            raise ValueError("请先完成沪市固定队列状态和逐年度分红核验")
    data = prepare(db, cfg, cut, wm, panel=ids, end=end)
    days, meta, table = data[:3]
    first = next(j for j, d in enumerate(days) if d >= begin)
    if recent:
        for kind in ("sh_right", "study_action"):
            for r in read(db, kind, cut, wm=wm, until=end):
                if r["uid"] not in table:
                    continue
                if r.get("check", "匹配") != "匹配":
                    if r.get("check") == "除权日状态待核":
                        halted_cash(table[r["uid"]], days, r["day"], r)
                    continue
                acts = table[r["uid"]]["actions"]
                if not acts.get(r["day"], {}).get("verified"):
                    acts[r["day"]] = r
    events = read(db, "event", cut, wm=wm, until=end)
    alerts = alert_days(
        [
            dict(e, title=e["title"].replace("立案调查", "立案告知书"))
            for e in events
            if e["uid"] in ids
        ],
        ids,
    )
    frames = {u: fund(db, u, cfg, cut, wm, days, first) for u in FUNDS}
    stocks = {}
    etfs = {}
    for v in ("候选",) if prefix else VARIANTS:
        variant = "双轨" if v in ("候选", "仅A", "仅B") else v
        stocks[v] = annual(
            run(
                selected(data, v), cfg, variant, first=first, strict=True, alerts=alerts
            ),
            cfg["capital"],
        )
        etfs[v] = funds(frames, cfg, days, v)
    if not prefix:
        stocks["持有"] = funds(frames, cfg, days, "持有", ("sh510300",))
        etfs["持有"] = funds(frames, cfg, days, "持有")
        eq = equal_index(days, table, data[5], cfg["capital"], first=first)
        stocks["等权毛指数"] = annual(dict(eq, orders=[], flags={}), cfg["capital"])
        if recent:
            for b in ["沪主板", "科创板"]:
                for v in ["双轨", "候选"]:
                    stocks[b + v] = annual(
                        run(
                            selected(data, v),
                            cfg,
                            "双轨",
                            b,
                            first=first,
                            strict=True,
                            alerts=alerts,
                        ),
                        cfg["capital"],
                    )
    for r in stocks.values():
        for e in r["orders"]:
            if e["side"] not in ("buy", "sell") or not e["qty"]:
                continue
            if (
                e["signal"] >= e["day"]
                or e.get("status") == "未知"
                or (e["side"] == "buy" and e.get("status", "正常") != "正常")
            ):
                raise ValueError("时点或状态核验失败")
    raw = sum(len(v) for j, v in data[3].items() if j >= first)
    kept = sum(len(v) for j, v in selected(data, "候选")[3].items() if j >= first)
    coverage = dict(
        样本数=len(ids),
        名册=data[6],
        后续退市=sum(meta[u]["end"] < "9999" for u in ids),
        公告涉及=len(alerts),
        信号数=raw,
        候选剩余=kept,
        在池状态日=sum(x["status_days"] for x in data[7].values()),
    )
    return dict(
        start=days[first],
        end=days[-1],
        ids=ids,
        coverage=coverage,
        audit=data[7],
        fund_audit={u: r[3] for u, r in frames.items()},
        stocks=stocks,
        etfs=etfs,
    )


def evaluate(db):
    cut = now()
    wm = mark(db)
    a = dict(cut=cut, wm=wm, code=fingerprint(), plan=PLAN, settings=settings())
    a["diag"] = build(db, cut, wm, True, "2026-12-25")
    a["hold"] = build(db, cut, wm)
    prefix = build(db, cut, wm, end="2017-12-31", prefix=True)
    for group in ("stocks", "etfs"):
        r = a["hold"][group]
        a[group] = dict(
            gate(r),
            prefix=compare_prefix(r["候选"], prefix[group]["候选"], "2017-12-31"),
        )
    return a


def main():
    from .sh_report import save

    db = connect(ROOT / "local/live.sqlite")
    try:
        a = evaluate(db)
    finally:
        db.close()
    dest = study_folder(ROOT / "output/live/sh-study", a["cut"])
    atomic(dest / "results.json", encode(a))
    save(dest, a)
    print(dest)


if __name__ == "__main__":
    main()
