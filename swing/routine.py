"""手动与定时共用同一更新流程。Windows 计划仅运行当前安装目录的程序。"""

import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager, closing
from datetime import date, datetime, timedelta
from hashlib import sha256
from .store import ROOT, atomic, encode, now, connect, read

STATUS = "local/update-state.json"
TASK = (
    "ChengXuan-Daily-" + sha256(str(ROOT.resolve()).lower().encode()).hexdigest()[:10]
)
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def task_path():
    return os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"), "System32", "schtasks.exe"
    )


def schedule(action):
    exe = ROOT / "澄选.exe"
    if (
        action not in ("enable", "disable", "check")
        or os.name != "nt"
        or not exe.is_file()
    ):
        raise ValueError("请在完整的 Windows 应用目录使用此功能")

    def call(*args):
        return subprocess.run(
            [task_path(), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
            creationflags=FLAGS,
        )

    def check():
        from xml.etree import ElementTree

        r = call("/Query", "/TN", TASK, "/XML")
        if r.returncode:
            return False
        raw = r.stdout
        if raw.startswith((b"\xff\xfe", b"<\x00")):
            xml = raw.decode("utf-16")
        else:
            try:
                xml = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                xml = raw.decode("mbcs")
        doc = ElementTree.fromstring(xml)
        path = doc.findtext(".//{*}Exec/{*}Command", "").strip('"')
        if (
            os.path.normcase(path) != os.path.normcase(str(exe))
            or doc.findtext(".//{*}Exec/{*}Arguments") != "--daily"
        ):
            raise ValueError("同名计划指向其他路径，未作修改")
        return doc.findtext(".//{*}Settings/{*}Enabled") != "false"

    try:
        active = check()
        if action == "enable" and not active:
            r = call(
                "/Create",
                "/SC",
                "DAILY",
                "/ST",
                "19:30",
                "/TN",
                TASK,
                "/TR",
                f'"{exe}" --daily',
                "/IT",
                "/RL",
                "LIMITED",
            )
            if r.returncode:
                raise ValueError(
                    "Windows 未允许创建计划，请检查当前用户的任务计划权限。"
                )
        elif action == "disable" and active:
            if call("/Delete", "/TN", TASK, "/F").returncode:
                raise ValueError("无法移除计划，请检查任务计划权限。")
        return active if action == "check" else check()
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Windows 计划服务暂时不可用") from exc


def status(root):
    try:
        data = json.loads((root / STATUS).read_text("utf8"))
        if data["state"] == "running" and datetime.fromisoformat(
            now()
        ) - datetime.fromisoformat(data["at"]) > timedelta(minutes=100):
            return dict(
                state="error", at=data["at"], message="上次运行中断，请重新更新。"
            )
        return data
    except (ValueError, KeyError, TypeError, OSError):
        return dict(state="idle", at="", message="")


@contextmanager
def exclusive(root, name="update.lock"):
    path = root / "local" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if not stream.tell():
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


@contextmanager
def writer(root, *, child=False):
    """日更子命令可复用流程锁，但每个实际写库进程必须亲自持有写锁。"""
    from contextlib import nullcontext

    with nullcontext(True) if child else exclusive(root) as session:
        if not session:
            raise ValueError("盘后更新、导入或恢复正在运行，请稍后重试")
        with exclusive(root, "writer.lock") as acquired:
            if not acquired:
                raise ValueError("数据库正在写入，请稍后重试")
            yield


def is_due(stamp, days, completed):
    today = stamp[:10]
    if date.fromisoformat(today).weekday() >= 5 or stamp[11:16] < "19:30":
        return False
    if days and days[0] <= today <= days[-1] and today not in days:
        return False
    return completed != today


def execute(root=ROOT, scheduled=False):
    with exclusive(root) as acquired:
        if not acquired:
            return dict(
                state="busy",
                at=now(),
                message="盘后更新、导入或恢复正在运行，请稍后重试",
            )
        if scheduled:
            with closing(connect(root / "local/live.sqlite")) as db:
                cal = read(db, "calendar", now())
            if not is_due(
                now(), cal[-1]["days"] if cal else [], status(root).get("completed")
            ):
                return dict(
                    state="skip", message="非计划交易时段或当日已完成", at=now()
                )

        def record(state, message, **extra):
            data = dict(state=state, message=message, at=now(), **extra)
            atomic(root / STATUS, encode(data))
            return data

        def invoke(module, *args):
            child_env = os.environ.copy()
            for name in ("SWING_WINDOW", "SWING_PARENT_PID", "SWING_DAILY_LOCK"):
                child_env.pop(name, None)
            if args[:1] == ("daily",):
                child_env["SWING_DAILY_LOCK"] = str(root)
            job = subprocess.run(
                [sys.executable, "-m", module, *args],
                cwd=root,
                env=child_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2400 if module == "swing" else 180,
                creationflags=FLAGS,
            )
            return job.returncode == 0

        def run(module, *args):
            try:
                if invoke(module, *args):
                    return True
            except subprocess.TimeoutExpired:
                pass
            if not scheduled or module not in ("swing", "swing.selection"):
                return False
            record("running", "数据更新未完成，60 秒后自动重试一次…")
            time.sleep(60)
            try:
                return invoke(module, *args)
            except subprocess.TimeoutExpired:
                return False

        try:
            record("running", "正在更新盘后行情和公告…")
            if not run("swing", "daily", "--full", "--sh"):
                return record(
                    "error", "收盘数据未通过检查，保留上次清单。请检查网络和数据日期。"
                )
            record("running", "正在核对基金净值和申购状态…")
            funds = run("swing.selection")
            record("running", "正在生成每日关注…")
            if not run("swing.spotlight", *([] if funds else ["--no-funds"])):
                return record("error", "简报已生成，关注清单没有更新。")
            evidence = run("swing", "evidence", "--sh")
            if not funds or not evidence:
                return record(
                    "partial",
                    "已生成清单。"
                    + ("基金更新失败，场外暂缺。" if not funds else "")
                    + ("公告索引未更新。" if not evidence else ""),
                )
            data = json.loads((root / "output/live/每日关注.json").read_text("utf8"))
            if scheduled and data["session"] != now()[:10]:
                return record(
                    "partial", f"尚无当日完整收盘数据，最近一期为 {data['session']}。"
                )
            return record(
                "done",
                f"已更新至 {data['session']}，本次关注 {len(data['picks'])} 项。",
                completed=data["session"],
            )
        except (ValueError, KeyError, OSError, subprocess.SubprocessError):
            return record("error", "本次更新未完成。请检查网络、磁盘空间及数据日期。")


if __name__ == "__main__":
    raise SystemExit(
        0 if execute(scheduled=True)["state"] in ("done", "skip", "running") else 1
    )
