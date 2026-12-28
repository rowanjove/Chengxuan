"""冻结规则的长期箱体异股检验。"""

from collections import defaultdict, Counter
from hashlib import sha256
from contextlib import closing
import numpy as np
from . import rangebox
from .box_panel import universe, START
from .watch_panel import BEGIN, END
from .sh_study import settings, annual, gate, fund, funds, CHECKS, halted_cash
from .store import ROOT, read, mark, connect, now, encode, fingerprint, atomic
from .portfolio import prepare, run
from .disclosures import alert_days
from .validation import compare_prefix, frozen_plan
from .__main__ import study_folder

PLAN = "7d275de7dc5f0c9e7e6ba2d52d7fcfda2652d624443e81d03f90459485bb82b2"


def check(db, cut, wm):
    if sha256(frozen_plan("0.10").encode()).hexdigest() != PLAN:
        raise ValueError("冻结方案有变动")
    ids = universe(read(db, "listing", cut, wm=wm))
    covered = {
        r["uid"]
        for r in read(db, "status_history", cut, wm=wm, until=START)
        if r["day"] == START and r["end"] == END and r["values"]
    }
    done = {
        (r["uid"], r["day"]) for r in read(db, "panel_div_check", cut, wm=wm, until=END)
    }
    missing = {(u, f"{y}-01-01") for u in ids for y in range(2012, 2016)} - done
    if len(ids) != 100 or set(ids) - covered or missing:
        raise ValueError(f"缺状态 {set(ids) - covered}，缺分红 {missing}")
    return ids


def signals(table, first):
    pool = defaultdict(list)
    for u, t in table.items():
        c = t["close"] * t["scale"]
        for j in np.flatnonzero(t["index"] >= 519):
            i = t["index"][j]
            if j < first or not t["box_turn"][i]:
                continue
            b = rangebox.analyse(c[i - 519 : i + 1], t["scale"][i])
            if b and b["ready"]:
                pool[j].append(
                    (
                        u,
                        "R 长期箱体",
                        rangebox.rank(b, t["liq"][i]),
                        b["stop"],
                        float(t["vol"][i]),
                        b,
                    )
                )
    # 序号只是当日的优先顺序，复用组合撮合的高分优先逻辑。
    return {
        j: [
            (u, k, -n, *rest)
            for n, (u, k, _, *rest) in enumerate(
                sorted(rows, key=lambda r: r[2], reverse=True)
            )
        ]
        for j, rows in pool.items()
    }


def evaluate(db, cut, wm, ids, end, prefix=False, *, start=START, begin=BEGIN):
    cfg = dict(settings(), history_start=start)
    data = prepare(db, cfg, cut, wm, panel=ids, end=end)
    days, meta, table = data[:3]
    first = next(i for i, d in enumerate(days) if d >= begin)
    for t in table.values():
        for day, action in list(t["actions"].items()):
            if begin <= day <= end:
                halted_cash(t, days, day, action)
    events = [
        dict(e, title=e["title"].replace("立案调查", "立案告知书"))
        for e in read(db, "event", cut, wm=wm, until=end)
        if e["uid"] in ids
    ]
    alerts = alert_days(events, ids)
    hits = signals(table, first)
    alt = (*data[:3], hits, *data[4:])
    results = {}
    for name in ("候选",) if prefix else ("双轨", "均线", *CHECKS):
        sim = run(
            alt if name in CHECKS else data,
            cfg,
            name,
            first=first,
            strict=True,
            alerts=alerts,
        )
        results[name] = annual(sim, cfg["capital"])
    if not prefix:
        frames = {"sh510050": fund(db, "sh510050", cfg, cut, wm, days, first)}
        results["持有"] = funds(frames, cfg, days, "持有", ("sh510050",))
    for sim in results.values():
        if any(
            e["side"] in ("buy", "sell") and e["qty"] and e["day"] <= e["signal"]
            for e in sim["orders"]
        ):
            raise ValueError("前视成交")
    coverage = dict(
        used=len(table),
        missing=sorted(set(ids) - set(table)),
        status=sum(a["status_days"] for a in data[7].values()),
        delisted=sum(meta[u]["end"] < "9999" for u in ids),
        events=len(events),
        alert_symbols=len(alerts),
        triggers=sum(map(len, hits.values())),
        symbols=len({v[0] for g in hits.values() for v in g}),
    )
    return results, coverage


def summarize(full, coverage):
    return dict(
        coverage=coverage,
        **gate(full),
        results={k: v["windows"] for k, v in full.items()},
        flags={k: v["flags"] for k, v in full.items()},
        exits=Counter(
            e["trigger"]
            for e in full["候选"]["orders"]
            if e["side"] == "sell" and e["qty"]
        ),
        skipped=Counter(
            e["reason"]
            for e in full["候选"]["orders"]
            if e["side"] == "buy" and not e["qty"]
        ),
    )


def main():
    from . import sh_panel
    import sys

    records = {}
    with closing(connect(ROOT / "local/live.sqlite")) as db:
        cut = now()
        wm = mark(db)
        ids = check(db, cut, wm)
        full, coverage = evaluate(db, cut, wm, ids, END)
        short, _ = evaluate(db, cut, wm, ids, "2014-12-31", True)
        prefix = compare_prefix(full["候选"], short["候选"], "2014-12-31")
        summary = dict(
            cut=cut,
            wm=wm,
            build=fingerprint(),
            plan=PLAN,
            prefix=prefix,
            **summarize(full, coverage),
        )
        if "--diagnostic" in sys.argv:
            old = sh_panel.cohort(read(db, "listing", cut, wm=wm))
            diag, info = evaluate(
                db, cut, wm, old, sh_panel.END, start="2013-01-01", begin=sh_panel.BEGIN
            )
            summary["diagnostic_2016_2018"] = summarize(diag, info)
            records["diagnostic_2016_2018"] = dict(ids=old, stocks=diag)
    dest = study_folder(ROOT / "output/live/box", cut)
    atomic(dest / "summary.json", encode(summary))
    atomic(dest / "records.json", encode(dict(ids=ids, stocks=full, **records)))
    print(dest, flush=True)


if __name__ == "__main__":
    main()
