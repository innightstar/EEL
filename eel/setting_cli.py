"""设定提案工具：会话 Agent 只说"想把这条写进设定"，不碰文件。

```bash
python -m eel.setting_cli propose --text "以后回答短一点，不叫主人"
```

输出只有一句抽象结果（调用方拿不到 persona JSON）。
仲裁通过后，执行者是一个独立的 ACP 会话：在副本上改，双裁判复核，
`AmendGate` 落盘（快照 + tag + git commit）。
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

from .setting import SettingProposal


def _apply_factory(repo: Path, patch: Path | None, timeout: float = 600.0):
    from .acpclient import AcpServer
    from .amend import AmendGate
    from .amend_chat import AmendBridge
    from integrations.deepseek import make_caller

    def apply(reason: str) -> dict:
        gate = AmendGate(repo, review_call=make_caller())
        server = AcpServer(patch=patch)
        try:
            bridge = AmendBridge(gate=gate, server=server, repo=repo,
                                 timeout=timeout)
            outcome = bridge.say(f"/amend {reason}")
        finally:
            try:
                server.close()
            except Exception:
                pass
        info = outcome.get("amend") or {}
        version = 0
        try:
            persona = json.loads(
                (repo / "specs" / "eel-persona.json").read_text(
                    encoding="utf-8"))
            version = int(persona.get("version") or 0)
        except Exception:
            pass
        return {"applied": bool(outcome.get("ok") or info.get("applied")),
                "blockers": info.get("blockers") or [],
                "commit": info.get("commit") or "",
                "tag": info.get("tag") or "",
                "version": version}

    return apply


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                      errors="replace")

    parser = argparse.ArgumentParser(prog="eel.setting_cli")
    parser.add_argument("action",
                        choices=("propose", "classify", "author", "retire",
                                 "status"))
    parser.add_argument("--text", default="")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--patch", default="specs/acp-image.patch.yml")
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--confirm", action="store_true",
                        help="确认身份/形象锚点变更（需主人执行）")
    args = parser.parse_args(argv)

    if args.action != "status" and not args.text.strip():
        print("需要 --text", file=sys.stderr)
        return 2

    if args.action == "status":
        import json as _json

        persona = _json.loads(
            (Path(args.repo) / "specs" / "eel-persona.json").read_text(
                encoding="utf-8"))
        print(f"版本 v{persona.get('version')}")
        print(f"基础设定：identity 1、style {len(persona.get('style') or [])}、"
              f"character {sum(len(v) for v in (persona.get('character') or {}).values())}")
        print(f"自己补充：{len(persona.get('authored') or [])} 条")
        print(f"已淘汰：{len(persona.get('retired') or [])} 条")
        for item in persona.get("authored") or []:
            print(f"  · authored：{item}")
        for item in persona.get("retired") or []:
            print(f"  × retired：{str(item)[:80]}")
        print(f"不变量 {len(persona.get('invariants') or [])} 条（不可删改）")
        return 0

    if args.action == "classify":
        from .setting import arbitrate

        ruling = arbitrate(args.text)
        print(json.dumps(ruling.to_dict(), ensure_ascii=False))
        return 0

    repo = Path(args.repo).resolve()
    patch = Path(args.patch)
    if not patch.is_absolute():
        patch = repo / patch
    proposal = SettingProposal(apply_call=_apply_factory(repo, patch,
                                                         args.timeout))
    if args.action == "author":
        result = proposal.author(args.text, confirmed=args.confirm)
    elif args.action == "retire":
        result = proposal.retire(args.text, confirmed=args.confirm)
    else:
        result = proposal.propose(args.text, confirmed=args.confirm)
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(result.get("summary") or result.get("reason") or result)
        if result.get("outcome") == "pending_confirmation":
            verb = ("retire" if args.action == "retire"
                    else "author" if args.action == "author" else "propose")
            print(f"确认命令：python -m eel.setting_cli {verb} --text "
                  f"\"{args.text}\" --confirm")
        if result.get("outcome") == "applied":
            print(f"（设定版本 v{result.get('version')}，"
                  f"commit {result.get('commit')}，tag {result.get('tag')}）")
    return 0 if result.get("outcome") != "error" else 1


if __name__ == "__main__":
    sys.exit(main())
