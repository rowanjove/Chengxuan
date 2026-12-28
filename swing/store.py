from datetime import datetime, timedelta, timezone, date
from pathlib import Path
import hashlib
import json
import sqlite3
import os
import time
import uuid
from contextlib import closing, contextmanager

ROOT = Path(__file__).resolve().parents[1]
TZ = timezone(timedelta(hours=8))


def now():
    return datetime.now(TZ).isoformat(timespec="seconds")[:19]


def encode(x):
    return json.dumps(
        x, ensure_ascii=False, sort_keys=True, allow_nan=False, default=str
    )


def config(home=ROOT):
    cfg = json.loads((ROOT / "config.example.json").read_text("utf8"))
    path = home / "private/config.json"
    if path.exists():
        cfg.update(json.loads(path.read_text("utf-8-sig")))
    datetime.strptime(cfg["cutoff"], "%H:%M")
    for k, v in cfg.items():
        if isinstance(v, (int, float)) and v < 0:
            raise ValueError(k)
    return cfg


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(data, encoding="utf8")
    os.replace(tmp, path)


@contextmanager
def snapshot_reader(path):
    """仅查询既有快照，不能创建数据库、升级表结构或写入记录。"""
    if not path.is_file():
        raise ValueError("未找到数据库，无法回放快照")
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    ) as db:
        db.row_factory = sqlite3.Row
        if db.execute("pragma user_version").fetchone()[0] not in (1, 2):
            raise ValueError("快照数据库版本不兼容")
        yield db


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("pragma foreign_keys=ON")
    v = db.execute("pragma user_version").fetchone()[0]
    if v > 2:
        raise ValueError("数据库需要更新版本")
    if not v:
        db.executescript("""
    BEGIN;
    CREATE TABLE facts(id INTEGER PRIMARY KEY, kind TEXT, uid TEXT, day TEXT, tag TEXT,
       published TEXT, seen TEXT, source TEXT, payload TEXT);
    CREATE INDEX lookup ON facts(kind,uid,day,tag,id);
    CREATE TABLE runs(id TEXT PRIMARY KEY,cut TEXT,watermark INTEGER,version TEXT,settings TEXT,result TEXT);
    CREATE TABLE attempts(id INTEGER PRIMARY KEY, stamp TEXT, task TEXT, result TEXT);
    PRAGMA user_version=1;
    COMMIT;""")
    if v < 2:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS daily_blocks(id INTEGER PRIMARY KEY REFERENCES facts(id), body BLOB NOT NULL);
        PRAGMA user_version=2;
        COMMIT;""")
    return db


def mark(db):
    return db.execute("select ifnull(max(id),0) from facts").fetchone()[0]


def put(db, kind, uid, day, data, source, seen=None, published="", tag=""):
    date.fromisoformat(day)
    seen = seen or now()
    for t in [seen, published]:
        if t and datetime.strptime(t, "%Y-%m-%dT%H:%M:%S").isoformat() != t:
            raise ValueError("时间格式")
    payload = encode(data)
    old = db.execute(
        "select payload,published,source from facts where kind=? and uid=? and day=? and tag=? order by id desc limit 1",
        (kind, uid, day, tag),
    ).fetchone()
    if old and tuple(old) == (payload, published, source):
        return 0
    if (
        kind in ("action", "trade")
        and old
        and json.loads(old["payload"]).get("verified")
        and not data.get("verified")
    ):
        return put(db, kind + "_observed", uid, day, data, source, seen, published, tag)
    if kind == "ledger":
        dup = db.execute(
            "select payload,uid,day from facts where kind='ledger' and tag=?", (tag,)
        ).fetchone()
        if not tag or (dup and tuple(dup) != (payload, uid, day)):
            raise ValueError("流水 ID 缺失或冲突")
        if dup:
            return 0
    db.execute(
        "insert into facts values(NULL,?,?,?,?,?,?,?,?)",
        (kind, uid, day, tag, published, seen, source, payload),
    )
    return 1


def read(db, kind, cut, uid=None, wm=None, until=None):
    sql = """SELECT * FROM (SELECT *,row_number() over(partition by uid,day,tag order by id desc) as rn
    FROM facts WHERE kind=? and day<=? and published<=? and seen<=? and id<=?"""
    args = [kind, until or cut[:10], cut, cut, wm if wm is not None else mark(db)]
    if uid is not None:
        sql += " and uid=?"
        args.append(uid)
    sql += ") WHERE rn=1 ORDER BY day,id"
    return [
        dict(
            json.loads(r["payload"]),
            **{
                k: r[k]
                for k in ("id", "uid", "day", "tag", "published", "seen", "source")
            },
        )
        for r in db.execute(sql, args)
    ]


def check_database(db):
    if db.execute("pragma integrity_check").fetchone()[0] != "ok":
        raise ValueError("数据库完整性检查失败")
    if db.execute("pragma foreign_key_check").fetchone():
        raise ValueError("数据库外键检查失败，存在无对应事实的记录")


def backup(db, target):
    if target.exists():
        raise ValueError("目标已存在")
    target.parent.mkdir(parents=True, exist_ok=True)
    # 独占创建，校验失败的文件不得当成成功备份使用。
    target.touch(exist_ok=False)
    try:
        with closing(sqlite3.connect(target)) as dest:
            db.backup(dest)
            check_database(dest)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def _live_stamp(live):
    if any(
        live.with_name(live.name + suffix).exists()
        for suffix in ("-journal", "-wal", "-shm")
    ):
        raise ValueError("存在数据库日志，请先退出应用并完成数据库恢复检查")
    if not live.exists():
        return None
    info = live.stat()
    return info.st_ino, info.st_size, info.st_mtime_ns


def _preserve_current(live):
    # 现库可能损坏，保留可供救援的原始字节，不把它当作已校验的备份。
    stamp = _live_stamp(live)
    if stamp is None:
        return None, None
    before = live.with_suffix(".before-" + uuid.uuid4().hex)
    digest = hashlib.sha256()
    with live.open("rb") as src, before.open("xb") as dest:
        while chunk := src.read(1024 * 1024):
            dest.write(chunk)
            digest.update(chunk)
        dest.flush()
        os.fsync(dest.fileno())
    with before.open("rb") as saved:
        if hashlib.file_digest(saved, "sha256").digest() != digest.digest():
            raise ValueError("恢复前的原库副本校验失败，未替换现库")
    if _live_stamp(live) != stamp:
        raise ValueError("现库在恢复过程中发生变化，未替换现库")
    return stamp, before


def _replace_live(tmp, live):
    # 只重试最终替换。每次都检查恢复前的文件身份和日志，避免覆盖等待期间的新数据。
    stamp, before = _preserve_current(live)
    for delay in (0, 0.1, 0.2, 0.4, 0.8):
        if delay:
            time.sleep(delay)
        if _live_stamp(live) != stamp:
            raise ValueError("现库在恢复过程中发生变化，未替换现库")
        try:
            os.replace(tmp, live)
            return
        except PermissionError as exc:
            failure = exc
    # 仅在原库仍原封不动时清理本次未使用的副本，保留任何已有备份。
    if before is not None and _live_stamp(live) == stamp:
        try:
            before.unlink(missing_ok=True)
        except OSError:
            pass
    raise ValueError(
        "数据库文件被占用或无替换权限。请关闭澄选启动器和其他访问数据库的程序，"
        "检查目录写入权限后再恢复。"
    ) from failure


def restore(path, live):
    if not path.is_file():
        raise ValueError("找不到备份")
    if live.exists() and path.samefile(live):
        raise ValueError("恢复来源不能是现库自身")
    tmp = live.with_suffix(".restore-" + uuid.uuid4().hex)
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    ) as src:
        if src.execute("pragma user_version").fetchone()[0] not in (1, 2):
            raise ValueError("版本不符")
        backup(src, tmp)
    try:
        # 检查实际即将替换的副本，避免检查与复制之间源库发生变化。
        with closing(
            sqlite3.connect(tmp.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            version = db.execute("pragma user_version").fetchone()[0]
            if version not in (1, 2):
                raise ValueError("版本不符")
            required = {
                "facts": "id kind uid day tag published seen source payload",
                "runs": "id cut watermark version settings result",
                "attempts": "id stamp task result",
            }
            if version == 2:
                required["daily_blocks"] = "id body"
            for table, columns in required.items():
                actual = [row[1] for row in db.execute(f"pragma table_info({table})")]
                if actual != columns.split():
                    raise ValueError("备份表结构不符：" + table)
            if (
                live.name == "live.sqlite"
                and db.execute(
                    "select 1 from facts where source='合成样本' limit 1"
                ).fetchone()
            ):
                raise ValueError("不能把演示数据恢复到真实账户")
        _replace_live(tmp, live)
    finally:
        tmp.unlink(missing_ok=True)


def fingerprint():
    h = hashlib.sha256()
    for p in sorted((ROOT / "swing").glob("*.*")):
        h.update(p.read_bytes())
    return h.hexdigest()[:12]
