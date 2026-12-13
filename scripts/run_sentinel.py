"""跑一个哨兵节点。

```bash
python -u scripts/run_sentinel.py --id s1
python -u scripts/run_sentinel.py --id s2
python -u scripts/run_sentinel.py --id s3
```

三个进程各自探测，通过 Redis 投票；多数派才动手，只有 leader 执行重启。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from eel.keepawake import KeepAwake  # noqa: E402
from eel.notify_desktop import toast  # noqa: E402
from eel.qqwatch import QQWatch, QQWatchConfig  # noqa: E402
from eel.sentinel import (  # noqa: E402
    RedisStore,
    Sentinel,
    SentinelConfig,
    SentinelStore,
)
from run_daemon import (  # noqa: E402
    bot_process_age_s,
    bot_processes,
    check_qq_online,
    health,
    kill_bot,
    load_env,
    notify_owner,
    read_napcat_token,
    restart_napcat,
    start_bot,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True, help="节点名，如 s1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--interval", type=int, default=10)
    parser.add_argument("--quorum", type=int, default=2)
    parser.add_argument("--redis", default="redis://127.0.0.1:6379/0")
    parser.add_argument("--sentinel-addrs", default="",
                        help="用 Redis Sentinel 发现主，如 127.0.0.1:26379,127.0.0.1:26380")
    parser.add_argument("--master-name", default="eel-master")
    parser.add_argument("--qq-watch", choices=("off", "dry", "on"),
                        default="on", help="盯 QQ 是否在线（掉线自动重启 + 报警）")
    parser.add_argument("--qq-interval", type=int, default=300)
    parser.add_argument("--keep-awake", choices=("on", "off"), default="on",
                        help="阻止系统休眠（24/7 服务必需）")
    parser.add_argument("--startup-grace", type=int, default=90,
                        help="bot 启动宽限秒数：期间 /health 不通也不算死")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    load_env()
    token = read_napcat_token()

    if args.keep_awake == "on":
        KeepAwake().start()

    log_path = ROOT / "runs" / f"sentinel-{args.id}.log"

    def log(message: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {message}"
        print(line, flush=True)
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    try:
        if args.sentinel_addrs:
            pairs = []
            for item in args.sentinel_addrs.split(","):
                host, _, port = item.strip().partition(":")
                pairs.append((host, int(port)))
            store = SentinelStore(pairs, args.master_name)
            log(f"使用 Redis Sentinel 发现主：{args.sentinel_addrs}")
        else:
            store = RedisStore(args.redis)
    except Exception as exc:
        log(f"Redis 不可用，哨兵无法仲裁：{exc}")
        return 2

    def probe() -> bool:
        if not bot_processes():
            return False
        if health(args.port) is not None:
            return True
        # 启动中的进程 /health 还不通，不能算死——否则三个哨兵会把它反复杀掉
        age = bot_process_age_s()
        if age is not None and age < args.startup_grace:
            return True
        return False

    def restart() -> bool:
        if args.dry_run:
            log("[dry-run] 本该重启 bot")
            return True
        kill_bot()
        return start_bot(args.port)

    def notify(text: str) -> bool:
        if args.dry_run:
            log(f"[dry-run] 本该报信：{text[:80]}")
            return True
        return notify_owner(text, args.port, token)

    # QQ 在线监测：bot 活着 ≠ 消息进得来（2026-12-13 掉了 36 小时没人知道）
    qq = None
    if args.qq_watch != "off":
        def qq_probe() -> bool | None:
            return check_qq_online(args.port, token)

        def qq_restart() -> bool:
            if args.qq_watch == "dry":
                log("[dry-run] 本该重启 NapCat")
                return True
            return restart_napcat(token)

        qq = QQWatch(
            config=QQWatchConfig(interval_s=args.qq_interval),
            store=store, probe=qq_probe, restart=qq_restart,
            notify=lambda text: notify_owner(text, args.port, token),
            fallback=lambda text: toast(text, "EEL: QQ 掉线",
                                        log_path=ROOT / "runs" / "ALERT.log"),
            log=log, state_path=ROOT / "runs" / f"qq-watch-{args.id}.json")

    config = SentinelConfig(interval_s=args.interval, quorum=args.quorum)
    node = Sentinel(id=args.id, config=config, store=store, probe=probe,
                    restart=restart, notify=notify, log=log)

    log(f"哨兵 {args.id} 启动：interval={args.interval}s "
        f"quorum={args.quorum} port={args.port} dry_run={args.dry_run}")

    while True:
        try:
            action = node.tick()
            log(f"[哨兵 {args.id}] {action}")
            if qq is not None:
                qq_action = qq.tick()
                if qq_action != "skip":
                    log(f"[QQ {args.id}] {qq_action}")
        except KeyboardInterrupt:
            log("退出")
            return 0
        except Exception as exc:
            log(f"[哨兵 {args.id}] 周期异常：{type(exc).__name__}: {exc}")
        time.sleep(max(1, args.interval))


if __name__ == "__main__":
    sys.exit(main())
