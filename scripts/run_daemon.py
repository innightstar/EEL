"""EEL bot 的守护进程。

独立进程跑：bot 崩了它能拉起，拉起失败能给 owner 发 QQ。

```bash
python -u scripts/run_daemon.py            # 真守
python -u scripts/run_daemon.py --dry-run  # 只观察，不启动不报信
```

判定"活着"的方式有两层：
1. 进程在（`run_qq_bot` 命令行匹配）；
2. `/health` 通（进程在但卡死也算死）。

第二层很重要：Python 进程可能活着但卡在某个死锁里，只看 PID 会漏。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(ROOT))

from eel.supervisor import Supervisor, SupervisorConfig  # noqa: E402

PYTHON = ("C:/Users/26512/.dsh/dsh-runtimes/dsh-primary-runtime/"
          "dependencies/python/python.exe")


def load_env() -> None:
    """把 DSH 的 .env 注入子进程环境（视觉/门控/记忆都要用）。"""
    import os

    env_file = Path.home() / ".dsh" / ".env"
    if not env_file.exists():
        return
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if not line.startswith("DEEPSEEK_API_KEY="):
            continue
        key = line.split("=", 1)[1].strip()
        os.environ.setdefault("VISION_BASE_URL", "https://api.deepseek.com")
        os.environ.setdefault("VISION_API_KEY", key)
        os.environ.setdefault("VISION_MODEL", "deepseek-flash")


def _log(message: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {message}"
    print(line, flush=True)
    try:
        path = ROOT / "runs" / "daemon.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def bot_processes() -> list[int]:
    """找出正在跑的 bot 进程（Windows）。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
             "Where-Object { $_.CommandLine -match 'run_qq_bot' } | "
             "ForEach-Object { $_.ProcessId }"],
            capture_output=True, text=True, timeout=30).stdout
    except (subprocess.SubprocessError, OSError):
        return []
    return [int(x) for x in out.split() if x.strip().isdigit()]


def bot_process_age_s() -> float | None:
    """最年轻的那个 bot 进程活了多久（秒）。没有进程返回 None。

    用途：哨兵判断"死了"之前先看是不是**还在启动**——
    启动期 /health 不通，误判会把它反复杀掉（实测踩过）。
    """
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
             "Where-Object { $_.CommandLine -match 'run_qq_bot' } | "
             "ForEach-Object { $_.CreationDate.ToString('o') }"],
            capture_output=True, text=True, timeout=30).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    import datetime

    ages = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            created = datetime.datetime.fromisoformat(line)
        except ValueError:
            continue
        now = datetime.datetime.now(created.tzinfo)
        ages.append((now - created).total_seconds())
    return min(ages) if ages else None


def health(port: int) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health",
                                    timeout=5) as resp:
            return json.loads(resp.read().decode())
    except (urllib.error.URLError, OSError, json.JSONDecodeError):
        return None


def bot_command(port: int) -> list[str]:
    """和 start_bot.ps1 保持同一套参数，避免两条启动路径漂移。"""
    return [
        str(PYTHON), "-u", "scripts/run_qq_bot.py",
        "--backend", "acp", "--send", "never",
        # L2 走哨兵发现：主从切换后写死的地址会连到只读从库（实测报 READONLY）
        "--hot-sentinel", "127.0.0.1:26379,127.0.0.1:26380",
        "--keep-awake", "on",
        "--adversary", "on", "--evolve", "on", "--amend", "on",
        "--memory", "on", "--group-gate", "semantic", "--gate-name", "鲸鱼娘",
        "--initiative", "on", "--initiative-prob", "0.03",
        "--mic", "off",
        "--initiative-idle", "180", "--initiative-cooldown", "900",
        "--explore", "on", "--explore-interval", "120",
        "--explore-idle", "60", "--explore-per-hour", "2",
        "--review", "on",
        "--port", str(port), "--host", "0.0.0.0",
        "--base-url", "http://127.0.0.1:3000",
        "--data-dir", str(ROOT / "runs" / "qq-bot"),
    ]


def kill_bot() -> None:
    for pid in bot_processes():
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, timeout=20)
        except (subprocess.SubprocessError, OSError):
            pass


def start_bot(port: int) -> bool:
    """直接 spawn，**不等待健康检查**。

    之前是调 start_bot.ps1，而脚本内部会等 40s 健康检查——
    守护进程被阻塞在整个等待里，期间既不 tick 也不报信。
    启动是否成功交给下一个 tick 的 is_alive() 判断。
    """
    kill_bot()
    out = (ROOT / "runs" / "bot.out.log").open("a", encoding="utf-8")
    err = (ROOT / "runs" / "bot.err.log").open("a", encoding="utf-8")
    try:
        subprocess.Popen(bot_command(port), cwd=str(ROOT),
                         stdout=out, stderr=err,
                         creationflags=getattr(subprocess,
                                               "CREATE_NO_WINDOW", 0))
    except (subprocess.SubprocessError, OSError) as exc:
        _log(f"启动失败：{exc}")
        return False
    finally:
        out.close()
        err.close()
    _log("[守护] 已 spawn bot")
    return True


def check_qq_online(port: int, token: str) -> bool | None:
    """QQ 在线吗？True/False/None（查不到不算掉线）。"""
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:3000/get_status",
            headers={"authorization": f"Bearer {token}"} if token else {})
        with urllib.request.urlopen(req, timeout=8) as resp:
            body = json.loads(resp.read().decode())
        return bool((body.get("data") or {}).get("online"))
    except Exception:
        return None


def napcat_webui_credential(token: str) -> str:
    """NapCat WebUI 认证：sha256(token + '.napcat') → POST /api/auth/login。"""
    import hashlib

    digest = hashlib.sha256(f"{token}.napcat".encode()).hexdigest()
    payload = json.dumps({"hash": digest}).encode()
    req = urllib.request.Request(
        "http://127.0.0.1:6099/api/auth/login", data=payload,
        headers={"content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = json.loads(resp.read().decode())
    return str(((body.get("data") or {}).get("Credential")) or "")


def restart_napcat(token: str) -> bool:
    """重启 NapCat（WebUI 的 /api/Process/Restart）。"""
    try:
        credential = napcat_webui_credential(token)
        if not credential:
            return False
        req = urllib.request.Request(
            "http://127.0.0.1:6099/api/Process/Restart",
            data=b"{}", method="POST",
            headers={"content-type": "application/json",
                     "authorization": f"Bearer {credential}"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode())
        return int(body.get("code", -1)) == 0
    except Exception as exc:
        _log(f"重启 NapCat 失败：{type(exc).__name__}: {exc}")
        return False


def read_napcat_token() -> str:
    """从 NapCat 配置里读 token，避免写死在脚本里。"""
    import glob
    import re

    for path in glob.glob(r"D:\NapCat\config\onebot11_*.json"):
        try:
            raw = Path(path).read_text(encoding="utf-8")
            match = re.search(r'"token"\s*:\s*"([^"]*)"', raw)
            if match:
                return match.group(1)
        except OSError:
            continue
    return ""


def notify_owner(text: str, port: int, token: str) -> bool:
    """通过 NapCat 发私聊给 owner。桥不通就是不通，如实返回 False。"""
    payload = json.dumps({"user_id": 2651208410, "message": text,
                          "auto_escape": True}).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{3000}/send_private_msg", data=payload,
        headers={"content-type": "application/json",
                 "authorization": f"Bearer {token}"} if token else
                {"content-type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode())
        return str(body.get("status") or "").lower() == "ok"
    except Exception as exc:
        _log(f"报信失败：{exc}")
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--dry-run", action="store_true",
                        help="只观察：不启动、不报信")
    parser.add_argument("--interval", type=int, default=15)
    parser.add_argument("--max-restarts", type=int, default=3)
    args = parser.parse_args(argv)

    load_env()
    token = read_napcat_token()
    if not token:
        _log("警告：没读到 NapCat token，报信可能失败")

    def alive() -> bool:
        pids = bot_processes()
        if not pids:
            return False
        snapshot = health(args.port)
        if snapshot is None:
            # 进程在但 /health 不通：先给它一点时间（可能刚启动）
            time.sleep(3)
            return health(args.port) is not None
        return True

    def start() -> bool:
        if args.dry_run:
            _log("[dry-run] 本该拉起 bot")
            return False
        return start_bot(args.port)

    def notify(text: str) -> bool:
        if args.dry_run:
            _log(f"[dry-run] 本该报信：{text[:80]}")
            return True
        return notify_owner(text, args.port, token)

    supervisor = Supervisor(
        config=SupervisorConfig(check_interval_s=args.interval,
                                max_restarts=args.max_restarts),
        is_alive=alive, start=start, notify=notify, log=_log,
        state_path=ROOT / "runs" / "daemon-state.json")

    _log(f"守护启动：port={args.port} interval={args.interval}s "
         f"max_restarts={args.max_restarts} dry_run={args.dry_run}")
    while True:
        try:
            action = supervisor.tick()
            _log(f"[守护] {action}（失败计数 "
                 f"{supervisor.state.consecutive_failures}）")
        except KeyboardInterrupt:
            _log("守护退出")
            return 0
        except Exception as exc:
            supervisor.note_error(f"{type(exc).__name__}: {exc}")
            _log(f"[守护] 周期异常：{exc}")
        time.sleep(supervisor.config.check_interval_s)


if __name__ == "__main__":
    sys.exit(main())
