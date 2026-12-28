"""本地公开风险证据索引。只读，采用生成时点，不修改日报冻结结果。"""

from collections import Counter
from urllib.parse import urlsplit
from .store import ROOT, read, connect, now, mark, atomic


def safe_url(link):
    try:
        url = urlsplit(link)
        if url.scheme == "https" and url.netloc in (
            "www.cninfo.com.cn",
            "www.szse.cn",
            "data.eastmoney.com",
            "www.bse.cn",
            "static.cninfo.com.cn",
        ):
            return link
    except ValueError:
        pass
    return ""


def render(db, out, *, sh_only=False):
    from jinja2 import Environment, FileSystemLoader, select_autoescape
    from .panel import status_blocks
    from .quotes import symbol

    cut = now()
    wm = mark(db)
    names = {r["uid"]: r["name"] for r in read(db, "meta", cut, wm=wm)}
    data = []
    sources = Counter()
    for r in reversed(read(db, "event", cut, wm=wm)):
        u = r["uid"]
        if sh_only and not symbol(u, names.get(u)):
            continue
        topics = r.get("topics", [])
        if not topics or topics == ["其他"]:
            topics = [r.get("category", "其他")]
        data.append(
            [
                u,
                names.get(u, "历史档案"),
                r["day"],
                r["title"],
                " / ".join(topics),
                r["source"],
                "终止或取消待核"
                if any(term in r["title"] for term in ("提前终止", "取消", "终止减持"))
                else r.get("phase", "待核"),
                r["seen"],
                safe_url(r.get("url", "")),
            ]
        )
        sources[r["source"]] += 1
    panel = n = recent_count = recent_bars = 0
    cnt = Counter()
    for b in status_blocks(db, cut, wm):
        if sh_only and not symbol(b["uid"]):
            continue
        if b["day"] == "2022-01-01":
            recent_count += 1
            recent_bars += len(b["values"])
        if b["day"] != "2016-01-01":
            continue
        panel += 1
        n += len(b["values"])
        for d, ref, close, st, halt in b["values"]:
            cnt["ST"] += st
            cnt["停牌"] += halt
    env = Environment(
        loader=FileSystemLoader(ROOT / "swing"), autoescape=select_autoescape(["html"])
    )
    html = env.get_template("evidence.html").render(
        sh_only=sh_only,
        cut=cut,
        wm=wm,
        events=data,
        sources=dict(sources),
        count=len({r[0] for r in data}),
        bars=n,
        recent_count=recent_count,
        recent_bars=recent_bars,
        cnt=cnt,
        panel=panel,
        bj=len(read(db, "bj_name", cut, wm=wm)),
    )
    atomic(out, html)
    return out


if __name__ == "__main__":
    db = connect(ROOT / "local/live.sqlite")
    try:
        print(render(db, ROOT / "output/live/风险证据.html"))
    finally:
        db.close()
