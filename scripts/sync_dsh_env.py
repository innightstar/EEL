"""把 DEEPSEEK_API_KEY 从 .credentials.yaml 搬到 $DSH_HOME/.env。

headless profile 明确不读 GUI 存的凭据（README 的 Credentials 段），
只认：启动环境 → <cwd>/.env → $DSH_HOME/.env。

这个脚本**不打印密钥**，只报告长度与目标文件。
"""

import io
import os
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

HOME = Path(os.environ.get("DSH_HOME") or Path.home() / ".dsh")
CRED = HOME / ".credentials.yaml"
ENV = HOME / ".env"


def extract_key(text: str) -> str:
    for line in text.splitlines():
        if line.strip().startswith("DEEPSEEK_API_KEY:"):
            return line.split(":", 1)[1].strip().strip("'\"")
    return ""


def main() -> int:
    if not CRED.exists():
        print(f"没有 {CRED}")
        return 2
    key = extract_key(CRED.read_text(encoding="utf-8"))
    if not key:
        print("凭据文件里没有 DEEPSEEK_API_KEY")
        return 2

    existing = ENV.read_text(encoding="utf-8") if ENV.exists() else ""
    lines = [ln for ln in existing.splitlines()
             if not ln.strip().startswith("DEEPSEEK_API_KEY=")]
    lines.append(f"DEEPSEEK_API_KEY={key}")
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"已写入 {ENV}（密钥长度 {len(key)}，不回显）")
    print(f"同文件还保留了 {len(lines) - 1} 行其它设置")
    return 0


if __name__ == "__main__":
    sys.exit(main())
