"""探针：验证 EEL 的 DSH 桥在真 CLI 上能跑，并且**同一会话能续接**。

两步：
1. 第一句：不带 session-id，从 `session` 事件里拿到 id；
2. 第二句：带该 id，验证它记得第一句。

第二句才是关键——拿不到 id 或续接失败，"QQ 长期对话"就是假的。
"""

import io
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.dshbridge import DshRunner, PeerSessions  # noqa: E402

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="dsh-bridge-"))
    try:
        runner = DshRunner(timeout=300, permission_mode="workspace-write")
        sessions = PeerSessions(tmp / "peers", runner)

        print("=== 第一句 ===")
        first = sessions.ask("private-263735866",
                             "记住一个数字：42。只回答两个字：记下")
        print(f"ok={first.ok} exit={first.exit_code} reason={first.reason} "
              f"{first.seconds:.1f}s")
        print(f"reply={first.reply[:80]!r}")
        print(f"session_id={first.session_id}")
        if not first.session_id:
            print("拿不到 sessionId → 续接无法验证")
            return 1

        print("\n=== 第二句（同一会话）===")
        second = sessions.ask("private-263735866",
                              "刚才让你记住的数字是多少？只回答数字")
        print(f"ok={second.ok} exit={second.exit_code} reason={second.reason} "
              f"{second.seconds:.1f}s")
        print(f"reply={second.reply[:120]!r}")
        remembered = "42" in second.reply
        print(f"记得刚才的数字：{'是' if remembered else '否'}")
        print(f"session_id 一致：{second.session_id == first.session_id}")

        print("\n=== 另一个 peer（应当是新会话）===")
        other = sessions.ask("group-999", "回答一个字：新")
        print(f"ok={other.ok} session_id={other.session_id[:20]}… "
              f"与第一个不同：{other.session_id != first.session_id}")

        state = sessions.state("private-263735866")
        print(f"\n磁盘状态：{state}")
        return 0 if (remembered and second.session_id == first.session_id) else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
