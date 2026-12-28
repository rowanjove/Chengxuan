"""0.8 固定方案的早期迁移检验。拒绝不完整的状态采集。"""

from hashlib import sha256
from .watch_panel import START, BEGIN, END, FUNDS, cohort
from .sh_study import settings, annual, gate, fund, funds, CHECKS, halted_cash
from .store import ROOT, read, mark, connect, now, encode, fingerprint, atomic
from .portfolio import prepare, run
from .disclosures import alert_days
from .validation import compare_prefix, frozen_plan
from .__main__ import study_folder

PLAN = "b40f4a4e669a2b63d7d61567406c6bb39615f4e2acbf46476ee2e9cf019d716b"


def check(db, cut, wm):
    if sha256(frozen_plan("0.8").encode()).hexdigest() != PLAN:
        raise ValueError("预登记已变化")
    ids = cohort(read(db, "listing", cut, wm=wm))
    expected = {(u, str(y) + "-01-01") for u in ids for y in range(2012, 2016)}
    done = {(r["uid"], r["day"]) for r in read(db, "panel_div_check", cut, wm=wm)}
    covered = {
        r[0]
        for r in db.execute(
            "select uid from facts where id<=? and seen<=? and kind='status_history' and day=? and json_extract(payload,'$.end')=?",
            (wm, cut, START, END),
        )
    }
    if len(ids) != 100 or expected - done or set(ids) - covered:
        raise ValueError(
            f"待核状态 {len(set(ids) - covered)}，权益年度 {len(expected - done)}"
        )
    return ids


def evaluate(db, cut, wm, ids, end, prefix=False):
    cfg = dict(settings(), history_start=START)
    data = prepare(db, cfg, cut, wm, panel=ids, end=end)
    days, meta, table = data[:3]
    first = next(i for i, d in enumerate(days) if d >= BEGIN)
    for t in table.values():
        for day, action in list(t["actions"].items()):
            if BEGIN <= day <= end:
                halted_cash(t, days, day, action)
    events = read(db, "event", cut, wm=wm, until=end)
    alerts = alert_days(
        [
            dict(e, title=e["title"].replace("立案调查", "立案告知书"))
            for e in events
            if e["uid"] in ids
        ],
        ids,
    )
    frames = {u: fund(db, u, cfg, cut, wm, days, first, merge180=True) for u in FUNDS}
    frames["sh510180"][3]["halted"] = ["2013-12-19", "2013-12-20"]
    stocks, etfs = {}, {}
    for name in ("候选",) if prefix else ("双轨", "均线", *CHECKS):
        opt = dict(cfg, study_band=name in CHECKS)
        v = "双轨" if name == "候选" else name
        stocks[name] = annual(
            run(data, opt, v, first=first, strict=True, alerts=alerts), cfg["capital"]
        )
        etfs[name] = funds(frames, opt, days, v, FUNDS)
    if not prefix:
        stocks["持有"] = funds(frames, cfg, days, "持有", ("sh510050",))
        etfs["同流动性门槛持有"] = funds(frames, cfg, days, "持有", FUNDS)
        # 被动对照不按策略成交额筛选，交易所申报和实际成交量约束仍适用。
        etfs["持有"] = funds(frames, dict(cfg, min_amount=0), days, "持有", FUNDS)
    for group in (stocks, etfs):
        for sim in group.values():
            for e in sim["orders"]:
                if (
                    e["side"] in ("buy", "sell")
                    and e["qty"]
                    and e["day"] <= e["signal"]
                ):
                    raise ValueError("前视成交")
    coverage = dict(
        start=days[first],
        end=days[-1],
        listed=len(ids),
        used=len(table),
        missing=sorted(set(ids) - set(table)),
        status=sum(v["status_days"] for v in data[7].values()),
        delisted=sum(meta[u]["end"] < "9999" for u in ids),
        events=len(alerts),
        funds={u: r[3] for u, r in frames.items()},
    )
    return dict(stocks=stocks, etfs=etfs, coverage=coverage)


def main():
    with connect(ROOT / "local/live.sqlite") as db:
        cut = now()
        wm = mark(db)
        ids = check(db, cut, wm)
        full = evaluate(db, cut, wm, ids, END)
        prefix = evaluate(db, cut, wm, ids, "2014-12-31", True)
    summary = dict(
        cut=cut, wm=wm, plan=PLAN, build=fingerprint(), coverage=full["coverage"]
    )
    for group in ("stocks", "etfs"):
        r = full[group]
        summary[group] = dict(
            gate(r),
            prefix=compare_prefix(r["候选"], prefix[group]["候选"], "2014-12-31"),
            results={k: v["windows"] for k, v in r.items()},
        )
    dest = study_folder(ROOT / "output/live/migration", cut)
    atomic(dest / "summary.json", encode(summary))
    atomic(dest / "records.json", encode(dict(full, ids=ids)))
    print(dest, flush=True)


if __name__ == "__main__":
    main()
