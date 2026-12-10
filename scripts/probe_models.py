"""列出 ACP 会话可选的模型，并检查是否声明支持图片。"""

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.acpclient import AcpServer  # noqa: E402

server = AcpServer(init_timeout=90)
try:
    caps = (server.ready or {}).get("agentCapabilities") or {}
    print("initialize 声明的能力：")
    print("  promptCapabilities:", json.dumps(caps.get("promptCapabilities"),
                                            ensure_ascii=False))

    import tempfile

    session = server.call("session/new",
                          {"cwd": tempfile.mkdtemp(prefix="acl-models-"),
                           "mcpServers": []}, timeout=120)
    print("\nsession/new 的 configOptions：")
    for option in session.get("configOptions") or []:
        print(f"  id={option.get('id')} category={option.get('category')} "
              f"current={option.get('currentValue')}")
        for group in option.get("options") or []:
            print(f"    组 {group.get('group')}")
            for item in group.get("options") or []:
                print(f"       {item.get('value')}  ({item.get('name')})")
finally:
    server.close()
