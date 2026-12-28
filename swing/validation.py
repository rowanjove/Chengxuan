"""锁定假设的跨时期检验，与日报和旧研究结果隔离。"""

from collections import Counter
from .disclosures import alert_days
from hashlib import sha256
import numpy as np
from .store import ROOT, read, mark, now, connect, atomic, encode, fingerprint, config
from .panel import cohort, START, END
from .portfolio import prepare, run
from .research import windows, run_one, payment_dates
from .signals import frame
from .__main__ import study_folder

FROZEN = "4a0b3a9263f1e05fa6b2345defe5231aa04c6c70cc33f7b14153f222bd2bc948"
SETTINGS = "8005a159957e8618dc87c0c7e51f82d27213d00651c4799fe1ee8a35c3ae6d21"


def intervals(curve, base):
    if [r["day"] for r in curve] != [r["day"] for r in base]:
        raise ValueError("对照日期错位")

    def log_returns(a):
        return np.diff(np.log([r["equity"] for r in a]))

    x, y = log_returns(curve), log_returns(base)
    rng = np.random.default_rng(20261226)
    starts = rng.integers(0, len(x), size=(2000, (len(x) + 19) // 20))
    idx = ((starts[:, :, None] + np.arange(20)) % len(x)).reshape(2000, -1)[:, : len(x)]
    dif = np.exp(x[idx].sum(axis=1)) - np.exp(y[idx].sum(axis=1))
    return [float(s) for s in np.quantile(dif, [0.025, 0.975])]


def assess(m, bases):
    advantage = all(
        m["net"] - b["net"] >= 0.02 - 1e-10
        and m["drawdown"] >= b["drawdown"] - 0.02 - 1e-10
        for b in bases
    )
    defense = all(
        abs(m["drawdown"]) <= 0.8 * abs(b["drawdown"]) + 1e-10
        and m["net"] >= b["net"] - 0.02 - 1e-10
        for b in bases
    )
    return dict(
        收益=advantage, 防守=defense, 样本=m["days"] >= 200 and len(m["holding"]) >= 30
    )


def state_summary(db, cut, wm, ids):
    rows = [
        x
        for r in read(db, "status_history", cut, wm=wm, until=END)
        if r["uid"] in ids and r["day"] == START and r["end"] == END
        for x in r["values"]
    ]
    return dict(
        状态行=len(rows),
        风险警示=sum(x[3] for x in rows),
        停牌=sum(x[4] for x in rows),
        权益记录=sum(
            r["uid"] in ids and "2019" <= r["day"][:4] <= "2021"
            for r in read(db, "panel_div", cut, wm=wm)
        ),
        查询年度数=sum(
            r["uid"] in ids and "2019" <= r["day"][:4] <= "2021"
            for r in read(db, "panel_div_check", cut, wm=wm)
        ),
    )


def compare_prefix(full, short, end):
    for key in ("curve", "orders"):
        early = [r for r in full[key] if r["day"] <= end]
        if early != short[key]:
            raise ValueError(f"追加未来数据改变了 {end} 前的 {key}")
    return dict(end=end, days=len(short["curve"]), events=len(short["orders"]))


def frozen_plan(version):
    path = ROOT / f"docs/冻结方案-{version}.md"
    if not path.is_file():
        raise ValueError(
            f"历史实验需要原始预登记文件 {path.name}，公开版不附带该文件。"
        )
    return path.read_text("utf-8-sig").strip()


def evaluate(db):
    protocol = frozen_plan("0.3")
    digest = sha256((protocol + "\n").encode()).hexdigest()
    if digest != FROZEN:
        raise ValueError("检验方案版本与冻结版本不一致")
    cfg = dict(config(ROOT / "docs"), history_start=START)
    if sha256(encode(cfg).encode()).hexdigest() != SETTINGS:
        raise ValueError("检验参数与冻结版本不符")
    cut = now()
    wm = mark(db)
    ids = cohort(read(db, "listing", cut, wm=wm))
    if len(ids) != 150 or set(ids) - {
        r["uid"]
        for r in read(db, "status_history", cut, wm=wm, until=END)
        if r["day"] == START and r["end"] == END
    }:
        raise ValueError("请先完成固定队列的逐日状态采集")
    stats = state_summary(db, cut, wm, ids)
    if stats["查询年度数"] != 450:
        raise ValueError("固定队列实施分红未查完")
    data = prepare(db, cfg, cut, wm, panel=ids, end=END)
    dates = data[0]
    first = next(i for i, d in enumerate(dates) if d >= "2019-01-01")
    etf = frame(db, "sh510300", cut, wm, START).loc[:END]
    regime = {r.Index: bool(r.c >= r.ma120) for r in etf.itertuples()}
    alerts = alert_days(read(db, "event", cut, wm=wm, until=END), ids)
    results = {}
    for name, var, gate, news in [
        ("原双轨", "双轨", False, True),
        ("均线", "均线", False, True),
        ("宽基过滤", "双轨", True, True),
        ("费用翻倍", "双倍成本", True, True),
        ("延迟一日", "延迟一日", True, True),
        ("去掉公告过滤", "双轨", True, False),
    ]:
        results[name] = run(
            data,
            cfg,
            var,
            first=first,
            strict=True,
            regime=regime if gate else None,
            alerts=alerts if news else None,
        )
    start = etf.index.get_loc(dates[first])
    part = etf.iloc[start - 250 :]
    curve, orders = run_one(
        read(db, "meta", cut, "sh510300", wm)[-1],
        part,
        cfg,
        "持有",
        sessions=dates,
        payouts=payment_dates(db, "sh510300", cut, wm),
    )
    if not any(e["side"] == "buy" and e["qty"] for e in orders):
        raise ValueError("持有组未成交")
    results["宽基持有"] = dict(
        curve=curve.reset_index().to_dict("records"),
        orders=orders,
        windows=windows(curve, orders, cfg["capital"]),
        flags={},
    )
    bases = ["原双轨", "均线", "宽基持有"]
    ci = {
        k: intervals(results["宽基过滤"]["curve"], results[k]["curve"]) for k in bases
    }
    measures = {
        k: assess(
            results[k]["windows"]["全期"],
            [results[b]["windows"]["全期"] for b in bases],
        )
        for k in ["宽基过滤", "费用翻倍", "延迟一日"]
    }
    # 只保留截至 2020 年的行情与公告，重建一次，逐日、逐事件核对。
    end = "2020-12-31"
    truncated = prepare(db, cfg, cut, wm, panel=ids, end=end)
    prefix = run(
        truncated,
        cfg,
        "双轨",
        first=first,
        strict=True,
        regime={d: v for d, v in regime.items() if d <= end},
        alerts=alert_days(read(db, "event", cut, wm=wm, until=end), ids),
    )
    audit = compare_prefix(results["宽基过滤"], prefix, end)
    return dict(
        cut=cut,
        wm=wm,
        settings=cfg,
        code=fingerprint(),
        protocol=digest,
        prefix=audit,
        ids=ids,
        coverage=data[6],
        audit=data[7],
        stats=stats,
        alerts=len(alerts),
        regime_days=sum(regime.get(d, False) for d in dates[first:]),
        results=results,
        intervals=ci,
        gates=measures,
    )


def report(a):
    lines = [
        "# 早期留出 · 固定队列",
        "",
        f"{a['cut']} · 代码 {a['code']} · 数据水位 {a['wm']} · 方案 {a['protocol'][:12]}",
        "",
        "2016 年初三组各 50 只，2019 年首日空仓开始，逐年延续，至 2021 年末。早期留出检验的是跨时期稳定性。基于当前档案重建，上市身份、退市回收和公告历史有缺失，不能视为真实前向结果。",
        "",
        encode(a["stats"]),
        "",
        f"未来数据检查通过。截断到 {a['prefix']['end']} 重新计算，{a['prefix']['days']} 个交易日的净值和 {a['prefix']['events']} 个账本事件与追加 2021 年后完全一致。相同历史版本下的检查不能证明当年已经拿到这些数据。",
        "",
        encode(a["coverage"]),
        "",
        "交易状态未知不成交。宽基低于 120 日均线时停止新增，既有持仓按原策略管理。高危公告标题从公告次日起筛查 30 天，只作压力假设。费用翻倍、延迟一日分别作用于新方案。",
        "",
        "|组合|区间|净收益|最大回撤|日均仓位|平仓|拒单率|",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for k, r in a["results"].items():
        for period, w in r["windows"].items():
            rate = "—" if w["rejection"] is None else f"{w['rejection']:.2%}"
            lines.append(
                f"|{k}|{period}|{w['net']:.2%}|{w['drawdown']:.2%}|{w['exposure']:.2%}|{len(w['holding'])}|{rate}|"
            )
    lines += [
        "",
        "## 风险与不确定性",
        "",
        f"宽基允许新增 {a['regime_days']} 日。命中公告筛查的样本证券 {a['alerts']} 只（含预热期）。",
        "",
    ]
    for k, r in a["results"].items():
        lines.append(
            f"- {k}　{encode(r['flags'])}　{encode(Counter(e['reason'] for e in r['orders'] if e['side'] in ('buy', 'sell') and e['reason']))}"
        )
    lines += [
        "",
        "配对循环分块重采样，20 交易日一块，2,000 次。以下为三年累计收益差的 95% 区间，单位为百分点。重采样不能消除资料缺失与选择偏差。",
        "",
    ]
    for k, (lo, hi) in a["intervals"].items():
        lines.append(f"- 宽基过滤减{k}　{100 * lo:.2f} 至 {100 * hi:.2f}")
    lines += [
        "",
        "## 预设门槛",
        "",
        encode(a["gates"]),
        "",
        "仍不接受策略优势。完整历史池、事件及可交易性没有全部验证。不得以表现最好的单一年份或压力情景替换预设主方案。",
    ]
    return "\n".join(lines)


def main():
    db = connect(ROOT / "local/live.sqlite")
    try:
        a = evaluate(db)
    finally:
        db.close()
    dest = study_folder(ROOT / "output/live/validation", a["cut"])
    atomic(dest / "results.json", encode(a))
    atomic(dest / "早期留出.md", report(a))
    print(dest)


if __name__ == "__main__":
    main()
