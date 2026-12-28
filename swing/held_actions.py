"""只核对研究回放中实际持有期间的沪深除权日。与账户、日报及早期留出隔离。"""

from contextlib import closing
from datetime import date
from pathlib import Path
import csv
import math
import json
import re
import socket
import sys
import time

from .panel import trading_days
from .panel_actions import parse
from .status import rows
from .store import ROOT, connect, read, put, now


def price_basis():
    result = {}
    with (ROOT / "templates/差异化分派依据.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            key = r["证券"], r["除权日"]
            url = r["来源"]
            if (
                key in result
                or not re.fullmatch(
                    r"https://static\.cninfo\.com\.cn/finalpage/\d{4}-\d{2}-\d{2}/\d+\.PDF",
                    url,
                )
                or url.split("/")[-2] > key[1]
                or not re.fullmatch("[0-9a-f]{64}", r["SHA256"])
            ):
                raise ValueError("分派依据冲突")
            cash, ratio, pc, pr = (
                float(r[k]) for k in ("实派每股", "实际倍数", "参考每股", "参考倍数")
            )
            if (
                not math.isfinite(cash + ratio + pc + pr)
                or not 0 <= pc <= cash
                or not 1 <= pr <= ratio
            ):
                raise ValueError("分派数值异常")
            result[key] = dict(
                cash=cash,
                ratio=ratio,
                price_cash=pc,
                price_ratio=pr,
                url=url,
                digest=r["SHA256"],
            )
    return result


def with_basis(u, day, action, bases):
    basis = bases.get((u, day))
    if basis and all(abs(action[k] - basis[k]) < 1e-8 for k in ("cash", "ratio")):
        return dict(basis, **action)
    return action


def needed(report):
    return {
        (e["uid"], e["day"])
        for group in report["results"].values()
        for e in group["orders"]
        if e["side"] in ("核对", "权益")
        and e["day"] >= "2022-01-01"
        and re.fullmatch("(sh60|sz00|sz30)[0-9]{4}|sh688[0-9]{3}", e["uid"])
    }


def applicable(day, action, history, prior=None):
    if prior and prior.get("verified"):
        return "已有核验"
    if prior and any(abs(prior[k] - action[k]) > 1e-5 for k in ("cash", "ratio")):
        return "权益记录不一致"
    if not action["cash"] and action["ratio"] == 1:
        return "无分配"
    if action["cash"] and not action["pay"]:
        return "缺派息日"
    if action["ratio"] != 1 and (
        not action["stock_day"]
        or date.fromisoformat(action["stock_day"]) < date.fromisoformat(day)
    ):
        return "送转上市日期待核"
    evidence = history.get(day)
    if not evidence or evidence.get("halt") or evidence["status"] not in ("正常", "ST"):
        return "除权日状态待核"
    prev = max(
        (d for d, r in history.items() if d < day and not r["halt"]), default=None
    )
    if not prev or (date.fromisoformat(day) - date.fromisoformat(prev)).days > 15:
        return "缺临近前收盘"
    expected = (
        history[prev]["close"] - action.get("price_cash", action["cash"])
    ) / action.get("price_ratio", action["ratio"])
    if abs(expected - evidence["ref"]) > 0.005001:
        return "与除权参考价不符"
    return "匹配"


def collect(db, report):
    import baostock as bs

    cut = now()
    bases = price_basis()
    known = {(a["uid"], a["day"]) for a in read(db, "study_action", cut)}
    jobs = needed(report) - known
    prior = {(a["uid"], a["day"]): a for a in read(db, "action", cut)}
    years = sorted(
        {(u, int(d[:4])) for u, d in jobs if not prior.get((u, d), {}).get("verified")}
    )
    if not years:
        return
    timeout = socket.getdefaulttimeout()
    socket.setdefaulttimeout(25)
    try:
        if bs.login().error_code != "0":
            raise ValueError("连接失败")
        errors = 0
        for i, (u, y) in enumerate(years, 1):
            try:
                data = [
                    parse(r, u, y)
                    for r in rows(
                        bs.query_dividend_data(
                            u[:2] + "." + u[2:], year=y, yearType="operate"
                        )
                    )
                ]
                history = trading_days(
                    read(db, "status_history", cut, u),
                    read(db, "trade", cut, u),
                    "2022-01-01",
                    cut[:10],
                )
                with db:
                    for d in sorted(
                        d for uid, d in jobs if uid == u and int(d[:4]) == y
                    ):
                        candidates = [r[1] for r in data if r and r[0] == d]
                        if len(candidates) != 1:
                            reason = "无匹配或多条实施记录"
                        else:
                            candidates[0] = with_basis(u, d, candidates[0], bases)
                            reason = applicable(
                                d, candidates[0], history, prior.get((u, d))
                            )
                        if reason == "匹配":
                            put(
                                db,
                                "study_action",
                                u,
                                d,
                                candidates[0],
                                "BaoStock 实施与除权参考价核对",
                            )
                        else:
                            put(
                                db,
                                "study_action_gap",
                                u,
                                d,
                                dict(reason=reason, records=candidates),
                                "BaoStock 实施核对",
                            )
                            print(u, d, reason, flush=True)
                errors = 0
                if i % 25 == 0 or i == len(years):
                    print(i, len(years), flush=True)
            except Exception as exc:
                print(u, y, type(exc).__name__, str(exc)[:60], flush=True)
                errors += 1
                if errors >= 3:
                    raise
                bs.logout()
                time.sleep(3)
                if bs.login().error_code != "0":
                    raise ValueError("重连失败")
            time.sleep(0.25)
    finally:
        socket.setdefaulttimeout(timeout)
        bs.logout()


if __name__ == "__main__":
    path = ROOT / "output/live/market"
    f = (
        Path(sys.argv[1]).resolve()
        if len(sys.argv) > 1
        else sorted(path.glob("*/results.json"))[-1]
    )
    if not f.resolve().is_relative_to(path.resolve()) or f.name != "results.json":
        raise ValueError("仅核对本机模拟组合")
    with closing(connect(ROOT / "local/live.sqlite")) as db:
        collect(db, json.loads(f.read_text("utf8")))
