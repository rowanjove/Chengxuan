"""临时本地主页。仅接受本机同源操作，行情刷新与盘后计算分开。"""

from contextlib import closing, suppress, contextmanager
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime
from pathlib import Path
import json
import os
import re
from .spotlight import overview
from .selection import FILE, Funds, nav_history, normalized
from .desk import EXAMPLES, Update, suggestions, history
import secrets
import threading
import time
import webbrowser

from .data import SEEDS
from .store import ROOT, config, read, now, connect, atomic, encode
from .quotes import INDEX, QuoteCache, freshness, phase, symbol

WATCH_FILE = Path("private/sh-watch.json")
LIMIT = 80


def sample_watch(root=ROOT):
    if (root / WATCH_FILE).exists():
        return False
    path = root / "private/config.json"
    return not path.exists() or "watch" not in json.loads(path.read_text("utf-8-sig"))


def otc(u):
    return isinstance(u, str) and bool(re.fullmatch(r"of[0-9]{6}", u))


def stored(cfg, root):
    file = root / WATCH_FILE
    if not file.exists():
        return (
            []
            if sample_watch(root)
            else [u for u in cfg["watch"] if symbol(u) or otc(u)]
        )
    values = json.loads(file.read_text("utf-8-sig"))
    # 旧名单的科创条目仅隐藏，修改可见自选时也保留。
    if not isinstance(values, list) or any(
        not isinstance(u, str)
        or not otc(u)
        and not re.fullmatch(r"sh(?:60[0-9]{4}|68[89][0-9]{3}|5[0-9]{5})", u)
        for u in values
    ):
        raise ValueError("自选文件无法读取，已保留原文件。请检查 private/sh-watch.json")
    return list(dict.fromkeys(values))


def watch(cfg, root=ROOT):
    return [u for u in stored(cfg, root) if symbol(u)]


def personal(cfg, root=ROOT):
    if not (root / WATCH_FILE).exists():
        return cfg
    return dict(
        cfg,
        watch=watch(cfg, root) + [u for u in cfg["watch"] if not u.startswith("sh")],
    )


class Home:
    def __init__(self, root=ROOT):
        self.root = root
        self.dbfile = root / "local/live.sqlite"
        self.store = root / "local/home-quotes.json"
        self.lock = threading.Lock()
        self.quote_lock = threading.Lock()
        self.version = None
        self.catalog = {}
        self.extra = {}
        self.update = Update(root)
        self.funds = Funds(root)
        self.fund_version = None
        self.token = secrets.token_urlsafe(24)
        try:
            values = json.loads(self.store.read_text("utf8"))
            if not isinstance(values, dict):
                raise ValueError
            for q in values.values():
                if not isinstance(q, dict) or len(q.get("time", "")) != 19:
                    raise ValueError
                datetime.strptime(q["time"], "%Y-%m-%dT%H:%M:%S")
        except (OSError, ValueError, TypeError):
            values = {}
        self.cache = QuoteCache(values)
        self.last = time.monotonic()
        self.reload()

    def sync_funds(self):
        if (self.root / FILE).is_file():
            stamp = (self.root / FILE).stat().st_mtime_ns
            if stamp != getattr(self, "fund_modified", None):
                self.funds.load()
                self.fund_modified = stamp
        data, self.fund_status = self.funds.snapshot()
        if self.fund_version is data:
            return
        shares = {u: m for u, m in self.catalog.items() if not otc(u)}
        self.catalog = {**data["stock"], **shares, **self.funds.catalog(data)}
        self.fund_version = data

    def reload(self):
        version = None
        if self.dbfile.exists():
            info = self.dbfile.stat()
            version = (info.st_mtime_ns, info.st_size, info.st_ino)
        if version and self.version == version:
            return
        if self.version and self.update.status["state"] == "running":
            return
        with self.quote_lock:
            cached = self.cache.values.copy()
        with closing(connect(self.dbfile)) as db:
            db.execute("begin")
            stamp = now()
            cat = {
                u: dict(name=name, board="沪主板" if u.startswith("sh60") else "ETF")
                for u, name in EXAMPLES.items()
            }
            for u, name, b, *_ in SEEDS:
                if symbol(u, name):
                    cat.setdefault(u, dict(name=name, board=b))
            for u, q in cached.items():
                if (
                    symbol(u, q.get("name"))
                    and q.get("name")
                    and q.get("board") in ("沪主板", "ETF")
                ):
                    cat.setdefault(u, dict(name=q["name"], board=q["board"]))
            labels = {r["uid"]: r for r in read(db, "category", stamp)}
            for m in read(db, "meta", stamp):
                u = m["uid"]
                if symbol(u, m["name"]) and m["kind"] in ("stock", "etf"):
                    cat[u] = dict(
                        name=m["name"], board=labels.get(u, m).get("board", m["board"])
                    )
            calendars = read(db, "calendar", stamp)
            self.calendar = calendars[-1]["days"] if calendars else []
            row = db.execute("""SELECT result FROM runs WHERE json_extract(result,'$.purpose') in ('daily','late_view')
                and (json_array_length(result,'$.rows')>0 or json_array_length(result,'$.scan')>0)
                and json_array_length(result,'$.errors')=0 ORDER BY rowid desc limit 1""").fetchone()
            result = json.loads(row[0]) if row else {}
            self.session = result.get("session")
            self.daily = {
                r["uid"]: {
                    k: r.get(k)
                    for k in (
                        "date",
                        "price",
                        "track",
                        "box",
                        "state",
                        "why",
                        "reason",
                        "stop",
                        "month",
                        "quarter",
                        "liq",
                        "liquidity",
                        "gates",
                        "score",
                    )
                }
                for r in result.get("scan", []) + result.get("rows", [])
                if symbol(r["uid"], r.get("name"))
            }
            cat.update(self.extra)
            self.catalog = cat
            self.fund_version = None
            self.sync_funds()
            if version is None:
                info = self.dbfile.stat()
                version = (info.st_mtime_ns, info.st_size, info.st_ino)
            self.version = version

    def pool(self):
        self.sync_funds()
        result = []
        for u, m in self.catalog.items():
            if otc(u):
                result.append(dict(uid=u, **m))
                continue
            r = self.daily.get(u, {})
            result.append(
                dict(
                    uid=u,
                    **m,
                    date=r.get("date"),
                    price=r.get("price"),
                    month=r.get("month"),
                    quarter=r.get("quarter"),
                    liq=r.get("liq") or r.get("liquidity"),
                    state=r.get("state"),
                    track=r.get("track"),
                    box={k: v for k, v in r["box"].items() if k != "path"}
                    if r.get("box")
                    else None,
                    why=r.get("why"),
                    reason=r.get("reason") or " / ".join(r.get("gates") or []),
                )
            )
        return dict(
            items=result,
            session=self.session,
            at=self.fund_version["at"],
            status=self.fund_status,
        )

    def search(self, payload):
        term = str(payload.get("q", "")).strip().lower()
        if len(term) > 40:
            raise ValueError("请缩短搜索内容")
        if (
            term.startswith(
                ("688", "689", "588", "589", "sh688", "sh689", "sh588", "sh589")
            )
            or ("科创" in term and "兰花科创" not in term)
            or "双创" in term
        ):
            return dict(items=[], total=0, excluded=True)
        if payload.get("online") is True:
            matches = suggestions(term)
            with self.lock:
                self.extra.update(matches)
                self.catalog = {**self.catalog, **matches}
        else:
            matches = {
                k: m
                for k, m in self.catalog.items()
                if normalized(term) in normalized(k + m["name"])
            }
        hits = [dict(uid=k, **m) for k, m in matches.items()]
        key = term if term.startswith("sh") else "sh" + term
        if symbol(key) and key not in self.catalog and not hits:
            hits.insert(0, dict(uid=key, name="查找 " + key[2:], board="联网确认"))
        return dict(items=hits[:40], total=len(hits))

    def identify(self, u):
        if otc(u) and u in self.catalog:
            return
        if not symbol(u):
            raise ValueError("请选择名册中的沪市主板股票、ETF 或场外指数基金")
        if u not in self.catalog:
            with self.quote_lock:
                self.cache.refresh([u], now(), True, True)
                q = self.cache.values.get(u, {})
                ok = u in self.cache.ok
            if (
                not ok
                or not symbol(u, q.get("name"))
                or q.get("board") not in ("沪主板", "ETF")
            ):
                raise ValueError("未找到这只沪市证券，请检查代码或稍后再试。")
            with self.lock:
                if u not in self.catalog:
                    self.extra[u] = dict(name=q["name"], board=q["board"])
                    self.catalog = {**self.catalog, **self.extra}

    def request(self, path, payload):
        self.last = time.monotonic()
        u = payload.get("uid")
        if path in ("/pool", "/funds", "/search", "/chart", "/data", "/watch"):
            with self.lock:
                self.sync_funds()
        if path in ("/pool", "/funds"):
            self.funds.start(force=path == "/funds")
            with self.lock:
                self.reload()
                return self.pool()
        if path == "/search":
            return self.search(payload)
        if path == "/overview":
            return overview(self.root)
        if path == "/schedule":
            from .routine import schedule

            if self.root.resolve() != ROOT.resolve():
                return dict(enabled=False)
            return dict(enabled=schedule(payload.get("action")))
        if path == "/update":
            return self.update.start()
        if path == "/status":
            return self.update.current()
        if path == "/chart":
            with self.lock:
                catalog, session = self.catalog, self.session
            if otc(u) and u in catalog:
                return nav_history(
                    self.root, u, catalog[u], payload.get("online") is True
                )
            if not symbol(u) or u not in catalog:
                raise ValueError("请先搜索证券")
            return history(self.root, u, session, payload.get("online") is True)
        if path not in ("/watch", "/data"):
            raise ValueError("无效请求")
        if u is not None:
            # 离线或某份额暂时不在名册时，允许查看或移除已有自选。
            missing_fund = otc(u) and u not in self.catalog
            if not (
                missing_fund
                and u in stored(config(self.root), self.root)
                and (path == "/data" or payload.get("action") in ("pin", "remove"))
            ):
                self.identify(u)
        with self.lock:
            self.reload()
            cfg = config(self.root)
            all_ids = stored(cfg, self.root)
            ids = [v for v in all_ids if symbol(v) or otc(v)]
            if path == "/watch":
                action = payload.get("action")
                if u is None or action not in ("add", "remove", "pin"):
                    raise ValueError("请选择股票或基金")
                if action == "add" and u not in ids:
                    if len(ids) >= LIMIT:
                        raise ValueError("自选已达 80 只，请先移除部分证券")
                    ids.insert(0, u)
                elif action == "remove" and u in ids:
                    ids.remove(u)
                elif action == "pin" and u in ids:
                    ids.remove(u)
                    ids.insert(0, u)
                atomic(
                    self.root / WATCH_FILE,
                    encode(ids + [v for v in all_ids if not symbol(v) and not otc(v)]),
                )
            examples = [] if ids else list(EXAMPLES)
            today = overview(self.root)
            ideas = list(
                dict.fromkeys(
                    p["uid"]
                    for group in [
                        today.get("picks", []),
                        *today.get("groups", {}).values(),
                    ]
                    for p in group[:5]
                    if p.get("bounds") and symbol(p.get("uid"), p.get("name"))
                )
            )
            codes = list(
                dict.fromkeys([*INDEX, *ids, *ideas, *examples] + ([u] if u else []))
            )
            codes = [v for v in codes if not otc(v)]
            stamp = now()
            calendar, daily, catalog, last_session = (
                self.calendar,
                self.daily,
                self.catalog,
                self.session,
            )
            phase_name, active = phase(stamp, calendar)
        if not payload.get("paused") or path == "/watch":
            with self.quote_lock:
                changed = not payload.get("paused") and self.cache.refresh(
                    codes, stamp, active, payload.get("force") is True
                )
                if changed or path == "/watch":
                    atomic(
                        self.store,
                        encode(
                            {
                                k: self.cache.values[k]
                                for k in codes
                                if k in self.cache.values
                            }
                        ),
                    )
        with self.quote_lock:
            quotes, ok = self.cache.values.copy(), self.cache.ok.copy()
        stamp = now()
        session = max(
            (
                d
                for d in calendar
                if d < stamp[:10] or d == stamp[:10] and stamp[11:16] >= "09:30"
            ),
            default=last_session,
        )

        def card(code):
            q = quotes.get(code)
            known = catalog.get(code, {})
            if otc(code):
                return dict(
                    uid=code,
                    name=known.get("name", code[2:]),
                    board="场外",
                    quote=None,
                    tag="单位净值" if known.get("date") else "待更新",
                    daily=known,
                    nav=known,
                )
            return dict(
                uid=code,
                name=INDEX.get(code)
                or known.get("name")
                or (q or {}).get("name", code),
                board=known.get("board") or (q or {}).get("board", "沪市"),
                quote=q,
                tag=freshness(q, stamp, active, code in ok, session),
                daily=daily.get(code),
            )

        return dict(
            stamp=stamp,
            phase=phase_name,
            active=active,
            session=last_session,
            cards=[card(k) for k in ids],
            ideas=[card(k) for k in ideas],
            examples=[card(k) for k in examples],
            focus=card(u) if u else None,
            indices=[card(k) for k in INDEX],
            catalog=len(catalog),
            report=(self.root / "output/live/日报.html").is_file(),
            risk=(self.root / "output/live/风险证据.html").is_file(),
            job=self.update.current(),
        )


@lru_cache(maxsize=1)
def page_assets():
    folder = ROOT / "swing"
    names = {
        "STYLE": "desk.css",
        "SKIN": "front.css",
        "SCRIPT": "desk.js",
        "PICK": "pick.js",
        "FRONT": "front.js",
    }
    return (
        (folder / "home.html").read_text("utf8"),
        {k: (folder / filename).read_text("utf8") for k, filename in names.items()},
    )


def home_page(token, nonce):
    template, assets = page_assets()
    values = dict(assets, TOKEN=token, NONCE=nonce)
    return re.sub(r"__([A-Z]+)__", lambda m: values[m[1]], template)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body, mime="application/json", nonce=None):
        if isinstance(body, dict):
            body = encode(body)
        if isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        frame = self.path in ("/report", "/risk")
        scripts = (
            f"'nonce-{nonce}'" if nonce else ("'unsafe-inline'" if frame else "'none'")
        )
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src {scripts}; connect-src 'self'; frame-src 'self'; frame-ancestors "
            + ("'self'" if frame else "'none'")
            + "; base-uri 'none'; form-action 'none'",
        )
        with suppress(ConnectionError):
            self.end_headers()
            self.wfile.write(body)

    def local(self):
        return self.headers.get("Host") == self.server.address

    def do_GET(self):
        app = self.server.app
        if not self.local():
            return self.reply(403, {})
        if self.path == "/":
            app.last = time.monotonic()
            nonce = secrets.token_urlsafe(24)
            return self.reply(200, home_page(app.token, nonce), "text/html", nonce)
        if self.path in ("/report", "/risk"):
            file = (
                app.root
                / "output/live"
                / ("日报.html" if self.path == "/report" else "风险证据.html")
            )
            if file.is_file():
                return self.reply(200, file.read_bytes(), "text/html")
        self.reply(404, {})

    def reject_post(self):
        self.close_connection = True
        self.reply(403, {})
        # Windows may reset the connection and lose the 403 if the request
        # body is still in flight. Discard only a bounded body, without parsing it.
        with suppress(OSError, ValueError):
            size = int(self.headers.get("Content-Length", "0"))
            if 0 < size <= 1024:
                self.connection.settimeout(0.25)
                self.rfile.read(size)

    def do_POST(self):
        app = self.server.app
        if self.path == "/quit":
            key = os.environ.get("SWING_WINDOW")
            if (
                not self.local()
                or not key
                or self.headers.get("Origin")
                or not secrets.compare_digest(self.headers.get("X-Launcher", ""), key)
            ):
                return self.reject_post()
            self.server.stop.set()
            return self.reply(200, {})
        if (
            not self.local()
            or self.headers.get("Origin") != "http://" + self.server.address
            or self.headers.get("X-Home") != app.token
        ):
            return self.reject_post()
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 1024:
                raise ValueError("请求长度错误")
            data = json.loads(self.rfile.read(n))
            if not isinstance(data, dict):
                raise ValueError("请求格式错误")
            result = app.request(self.path, data)
        except ValueError as exc:
            return self.reply(400, dict(error=str(exc)[:100]))
        except Exception:
            return self.reply(
                503, dict(error="本地数据暂不可用，请检查数据库及自选配置")
            )
        self.reply(200, result)


def make_server(app):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.app = app
    server.stop = threading.Event()
    server.address = f"127.0.0.1:{server.server_port}"
    server.timeout = 1
    return server


@contextmanager
def launcher_alive():
    # 持有原启动器句柄，避免进程号重用；虚拟环境中 Python 可能经重定向器启动。
    pid = os.environ.get("SWING_PARENT_PID", "")
    if os.name != "nt" or not os.environ.get("SWING_WINDOW") or not pid.isdecimal():
        yield None
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
    if not handle:
        yield lambda: False
        return
    try:
        yield lambda: kernel.WaitForSingleObject(handle, 0) == 258  # WAIT_TIMEOUT
    finally:
        kernel.CloseHandle(handle)


def keep_serving(app, alive):
    if alive is not None:
        return alive()
    return app.update.status["state"] == "running" or time.monotonic() - app.last < 300


def serve(open_page):
    with launcher_alive() as alive, make_server(Home()) as server:
        if alive and not alive():
            return
        url = "http://" + server.address + "/"
        print(url, flush=True)
        print(
            "主页运行中。关闭启动器后退出。"
            if alive
            else "主页运行中。关闭此窗口或无访问 5 分钟后退出。",
            flush=True,
        )
        if open_page:
            webbrowser.open(url)
        try:
            while not server.stop.is_set() and keep_serving(server.app, alive):
                server.handle_request()
        except KeyboardInterrupt:
            pass
