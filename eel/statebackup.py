"""状态备份：把训练中的资产镜像进主仓，让远端 history 成为训练轨迹。

## 为什么不能只靠 `runs/long-state`

那是一个嵌套 git 仓，而 `runs/` 被 `.gitignore` 排除——**它只存在本机**。
几百轮的资产遇到一次误删/磁盘故障就全没了，`reports/` 里只剩日志。

## 做法

每轮落一次 `state/mirror.json`，并在**主仓**提交一次。

- 主仓有远端，所以每轮资产都在备份里；
- 提交信息带轮次与面积，`git log` 直接就是训练曲线；
- 嵌套仓仍然保留：它管**快速回退**，主仓管**持久备份**，职责不同。

代价是主仓会多出 N 次提交（每轮一次）。对长期迭代这是**特性不是负担**——
它把"什么时候因为什么改了多少"写进了不可篡改的历史。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path("state") / "mirror.json"


def snapshot(assets) -> dict[str, Any]:
    """把 AssetSet 规范化成可比较、可 diff 的字典（按 id 排序）。"""
    payload: dict[str, Any] = {"roots": list(assets.roots), "assets": {}}
    for asset_id in sorted(assets.assets):
        asset = assets.assets[asset_id]
        payload["assets"][asset_id] = {
            "kind": str(asset.kind),
            "tool": (asset.action.tool if asset.action else None),
            "args": (asset.action.args if asset.action else {}) or {},
            "reads": sorted(asset.reads),
            "writes": sorted(asset.writes),
            "expects": list(asset.expects or []),
            "children": list(asset.children or []),
            "claim": (asset.why.claim if asset.why else ""),
        }
    return payload


def mirror(assets, path: Path | str = DEFAULT_PATH) -> Path:
    """写镜像文件。内容规范化，保证同样的资产产同样的文件（可 diff）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(snapshot(assets), ensure_ascii=False,
                                 indent=2, sort_keys=True) + "\n",
                      encoding="utf-8")
    return target


def commit_mirror(repo_root: Path | str, message: str,
                  path: Path | str = DEFAULT_PATH) -> str:
    """把镜像提交进主仓（只 add 这一个文件）。返回 commit sha，无变化返回空串。"""
    root = Path(repo_root)
    target = Path(path)
    rel = target.as_posix()
    _git(root, "add", rel)
    staged = _git(root, "diff", "--cached", "--name-only")
    if not staged.strip():
        return ""
    _git(root, "-c", "user.name=EEL Replica", "-c", "user.email=eel@local",
         "commit", "-q", "-m", message, "--", rel)
    return _git(root, "rev-parse", "HEAD").strip()


def _git(root: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=str(root), capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败：{proc.stderr.strip()}")
    return proc.stdout
