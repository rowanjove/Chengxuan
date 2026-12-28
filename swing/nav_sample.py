"""固定份额的历史净值及披露涨跌幅。保留原始数据与时间，不覆盖旧版本。"""

from datetime import datetime
import json
import math
import re
import time
from hashlib import sha256
import requests
from .store import ROOT, TZ, now, atomic, encode

CODES = (
    "270042",
    "006479",
    "110020",
    "519180",
    "202015",
    "020011",
    "050002",
    "050025",
    "000071",
)
FOLDER = ROOT / "local/nav-sample"


def parse(raw, code):
    text = raw.decode("utf-8-sig")
    if not re.search(r'\bfS_code\s*=\s*"' + code + '"', text):
        raise ValueError("份额不符")
    name = re.search(r'\bfS_name\s*=\s*"([^"]+)"', text)
    m = re.search(r"\bData_netWorthTrend\s*=\s*(\[[^;]*\])\s*;", text)
    if not name or not m:
        raise ValueError("净值结构异常")
    rows = []
    for x in json.loads(m[1]):
        d = datetime.fromtimestamp(x["x"] / 1000, TZ).date().isoformat()
        p = float(x["y"])
        r = x.get("equityReturn")
        if not math.isfinite(p) or p <= 0 or rows and d <= rows[-1][0]:
            raise ValueError("净值或日期异常")
        if r is not None and not (math.isfinite(r) and r > -100):
            raise ValueError("增长率异常")
        rows.append([d, p, r, x.get("unitMoney") or ""])
    if not rows:
        raise ValueError("无历史净值")
    return dict(name=name[1], rows=rows, sha=sha256(raw).hexdigest())


def collect():
    FOLDER.mkdir(parents=True, exist_ok=True)
    for code in CODES:
        url = f"https://fund.eastmoney.com/pingzhongdata/{code}.js"
        try:
            resp = requests.get(url, timeout=(4, 20), allow_redirects=False)
            resp.raise_for_status()
            info = parse(resp.content, code)
            digest = info["sha"]
            file = FOLDER / (code + "-" + digest + ".dat")
            if not file.exists():
                file.write_bytes(resp.content)
            if sha256(file.read_bytes()).hexdigest() != digest:
                raise ValueError("原始资料校验失败")
            atomic(
                FOLDER / (code + ".json"), encode(dict(at=now(), url=url, sha=digest))
            )
            print(
                code,
                info["name"],
                len(info["rows"]),
                info["rows"][0][0],
                info["rows"][-1][0],
                flush=True,
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(code, type(exc).__name__, str(exc)[:80], flush=True)
        time.sleep(0.6)


def load(code):
    m = json.loads((FOLDER / (code + ".json")).read_text("utf8"))
    raw = (FOLDER / (code + "-" + m["sha"] + ".dat")).read_bytes()
    info = parse(raw, code)
    if info["sha"] != m["sha"]:
        raise ValueError("净值文件校验失败")
    return dict(info, **m)


if __name__ == "__main__":
    collect()
