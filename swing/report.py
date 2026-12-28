from jinja2 import Environment, FileSystemLoader, select_autoescape
from .daily import build
import uuid
import json
from .store import ROOT, encode, atomic


def render(db, cfg, cut, dest, demo=False, replay=False, errors=(), frozen=None):
    if frozen:
        old = db.execute("select * from runs where id=?", (frozen,)).fetchone()
        if not old:
            raise ValueError("找不到该快照")
        data = json.loads(old["result"])
        cfg = json.loads(old["settings"])
        replay = True
    else:
        data = build(db, cfg, cut, errors=errors)
        data["purpose"] = (
            "replay" if replay else ("late_view" if cfg.get("late_view") else "daily")
        )
        previous = db.execute(
            """select result from runs where substr(cut,1,10)<?
               and json_extract(result,'$.purpose')='daily'
               and json_array_length(result,'$.errors')=0 and json_array_length(result,'$.rows')>0
               order by cut desc,rowid desc limit 1""",
            (cut[:10],),
        ).fetchone()
        prior = json.loads(previous[0]) if previous else {}
        before = {r["uid"]: r for r in prior.get("rows", [])}
        before.update({r["uid"]: r for r in prior.get("scan", [])})
        for x in data["rows"] + data.get("scan", []):
            p = before.get(x["uid"])
            x["diff"] = (
                "首次"
                if not p
                else (
                    "延续"
                    if (p["track"], p["state"], p.get("qty", 0))
                    == (x["track"], x["state"], x.get("qty", 0))
                    else p["track"] + " · " + p["state"] + " → " + x["state"]
                )
            )
        for x in data["holds"]:
            p = next((z for z in prior.get("holds", []) if z["uid"] == x["uid"]), None)
            x["diff"] = "新增待办" if not p or p["todo"] != x["todo"] else "延续"
        data["prior"] = prior.get("session", "暂无")
        data["run"] = uuid.uuid4().hex[:16]
        with db:
            db.execute(
                "insert into runs values(?,?,?,?,?,?)",
                (data["run"], cut, data["wm"], data["hash"], encode(cfg), encode(data)),
            )
    data = json.loads(encode(data))
    env = Environment(
        loader=FileSystemLoader(ROOT / "swing"), autoescape=select_autoescape(["html"])
    )
    from .home import sample_watch

    html = env.get_template("report.html").render(
        **data,
        cfg=cfg,
        demo=demo,
        replay=replay,
        sample_watch=not demo and not replay and sample_watch(),
    )
    name = data["cut"].replace(":", "") + "-" + data["run"] + ".html"
    path = dest / ("replay" if replay else "archive") / name
    atomic(path, html)
    if not replay:
        if data["errors"] or not (data["rows"] or data.get("scan")):
            atomic(dest / "采集异常.html", html)
            return dest / "采集异常.html"
        atomic(dest / "日报.html", html)
        return dest / "日报.html"
    return path
