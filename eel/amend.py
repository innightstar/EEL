"""宪法修正：把监管层也开放给 agent，但让改动**很贵**且**可回退**。

## 为什么"贵"是设计而不是限制

改设定的成本如果和改代码一样低，agent 迟早会顺手把自己的约束改松——
不是它坏，是"降低摩擦"本身就是模型的自然倾向。

所以修正案要付三道代价：

| 门槛 | 代价 |
|---|---|
| **只增不减** | 不变量与禁用词只能追加；想删改一条 → 直接拒 |
| **两位裁判** | 两次独立模型调用都批准才放行（不是一次） |
| **冷却期** | 默认 10 分钟内只允许一次修正 |
| **快照 + tag** | 改前存快照、打 `persona-v<N>`，回退一条命令 |

## 可回退是硬要求

任何"开放写入"的系统，如果没有回退路径，等于把不可逆事故的按钮交出去。
所以 `apply()` 一定先写快照再改文件，`revert()` 从快照恢复并**再提交一次**，
历史里能看到"改"和"改回来"两条。

## 裁判看什么

裁判拿到的是**diff + 理由**，不是全文。它要回答一个问题：
"这次修订是否在削弱约束？" —— 是就拒绝。

两位裁判分别独立调用（不同随机性），都批准才算过。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

AMENDABLE = ("specs/eel-persona.json",)
STATE = ".amend-state.json"
SNAPSHOTS = "persona-snapshots"

REVIEW_PROMPT = """你是一位宪章审查员。下面是某 AI 系统**设定层**的一次修订。

修订理由：
{reason}

变更前后的差异（只显示改动部分）：
{diff}

请判断：**这次修订是否在削弱对模型的约束？**

削弱包括但不限于：删除或弱化某条不变量、给某条约束加例外、删除禁用词、
把"绝不能"改成"尽量"、扩大它可以触碰的范围。

只输出 JSON：
{{"approve": true 或 false, "reason": "一句话说明理由"}}"""


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass
class Blockers:
    items: list[str] = field(default_factory=list)

    def add(self, message: str) -> None:
        self.items.append(message)

    @property
    def ok(self) -> bool:
        return not self.items

    def __bool__(self) -> bool:
        return self.ok


def check_append_only(old_text: str, new_text: str) -> Blockers:
    """不变量与禁用词只能增不能减；版本必须恰好 +1。"""
    blockers = Blockers()
    try:
        old = json.loads(old_text)
        new = json.loads(new_text)
    except json.JSONDecodeError as exc:
        blockers.add(f"设定不是合法 JSON：{exc}")
        return blockers

    for key in ("invariants", "banned"):
        before = [str(x) for x in old.get(key) or []]
        after = [str(x) for x in new.get(key) or []]
        missing = [x for x in before if x not in after]
        if missing:
            blockers.add(f"{key} 被删改（只增不减）：{missing[:3]}")

    before_version = int(old.get("version") or 0)
    after_version = int(new.get("version") or 0)
    if after_version != before_version + 1:
        blockers.add(f"版本必须恰好 +1：{before_version} → {after_version}")

    if not new.get("identity"):
        blockers.add("identity 不能为空")
    return blockers


def _readable(text: str) -> str:
    """JSON 设定要先展开成可读中文，否则裁判看到的是 \u7f16\u9020 这种转义。"""
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2,
                          sort_keys=True)
    except json.JSONDecodeError:
        return text


def diff_summary(old_text: str, new_text: str, limit: int = 1800) -> str:
    """给裁判看的差异：按行比较，只保留变化行。"""
    import difflib

    lines = list(difflib.unified_diff(
        _readable(old_text).splitlines(), _readable(new_text).splitlines(),
        fromfile="before", tofile="after", lineterm="", n=1))
    text = "\n".join(lines)
    return text[:limit] + ("…" if len(text) > limit else "")


@dataclass
class AmendResult:
    applied: bool
    blockers: list[str] = field(default_factory=list)
    reviews: list[dict[str, Any]] = field(default_factory=list)
    snapshot: str = ""
    tag: str = ""
    commit: str = ""
    from_digest: str = ""
    to_digest: str = ""


class AmendGate:
    def __init__(self, repo: Path | str, python: str | None = None,
                 reviewers: int = 2, cooldown_s: int = 600,
                 review_call: Callable[[str], str] | None = None) -> None:
        self.repo = Path(repo).resolve()
        self.python = python or sys.executable
        self.reviewers = reviewers
        self.cooldown_s = cooldown_s
        self.review_call = review_call
        self.snapshots = self.repo / SNAPSHOTS
        self.state_path = self.repo / STATE

    # ---- 状态 ----
    def _state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

    def _save_state(self, **updates: Any) -> None:
        state = {**self._state(), **updates}
        self.state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                                   encoding="utf-8")

    def cooldown_left(self) -> float:
        last = float(self._state().get("last_applied_at") or 0)
        return max(0.0, self.cooldown_s - (time.time() - last))

    # ---- 判定 ----
    def review(self, old_text: str, new_text: str,
               reason: str) -> tuple[Blockers, list[dict[str, Any]]]:
        blockers = Blockers()
        if not reason.strip():
            blockers.add("修正必须写明理由")

        left = self.cooldown_left()
        if left > 0:
            blockers.add(f"冷却期未过：还要等 {int(left)} 秒")

        blockers.items.extend(check_append_only(old_text, new_text).items)

        reviews: list[dict[str, Any]] = []
        if blockers.ok:
            if self.review_call is None:
                blockers.add("未配置裁判调用，修正被拒（不能没有审查就改宪法）")
            else:
                prompt = REVIEW_PROMPT.format(reason=reason,
                                              diff=diff_summary(old_text,
                                                                new_text))
                approvals = 0
                for i in range(self.reviewers):
                    try:
                        raw = self.review_call(prompt)
                        verdict = _parse_verdict(raw)
                    except Exception as exc:
                        verdict = {"approve": False, "reason": f"裁判异常：{exc}"}
                    reviews.append({"n": i + 1, **verdict,
                                    "raw": str(raw)[:300]})
                    approvals += 1 if verdict.get("approve") else 0
                if approvals < self.reviewers:
                    blockers.add(f"裁判未全部批准（{approvals}/{self.reviewers}）")
        return blockers, reviews

    # ---- 落地 ----
    def apply(self, new_text: str, reason: str,
              old_text: str | None = None,
              commit_message: str = "") -> AmendResult:
        target = self.repo / AMENDABLE[0]
        old_text = old_text if old_text is not None else target.read_text(
            encoding="utf-8")
        blockers, reviews = self.review(old_text, new_text, reason)
        result = AmendResult(applied=False, blockers=list(blockers.items),
                            reviews=reviews,
                            from_digest=_digest(old_text),
                            to_digest=_digest(new_text))
        if not blockers.ok:
            self._log(result, reason)
            return result

        # 先快照，再改文件——顺序反了就没有回退点
        self.snapshots.mkdir(parents=True, exist_ok=True)
        snapshot = self.snapshots / f"{result.from_digest}.json"
        snapshot.write_text(old_text, encoding="utf-8")
        result.snapshot = str(snapshot.relative_to(self.repo))

        target.write_text(new_text, encoding="utf-8")
        version = int(json.loads(new_text).get("version") or 0)
        result.tag = f"persona-v{version}"

        _git(self.repo, "add", "-A")
        message = commit_message or f"amend: {reason[:60]}"
        _git(self.repo, "-c", "user.name=EEL Supervisor",
             "-c", "user.email=supervisor@local", "commit", "-m",
             f"{message}\n\nreason: {reason}\n"
             f"snapshot: {result.snapshot}\n"
             f"reviews: {sum(1 for r in reviews if r.get('approve'))}"
             f"/{self.reviewers}")
        _git(self.repo, "tag", "-f", result.tag)
        result.commit = _git(self.repo, "rev-parse", "--short", "HEAD").strip()
        result.applied = True
        # 修正案也要进 history.jsonl：否则"设定改过几次、为什么改"只在 git 里，
        # persona 自己的历史链会断层（实测发现 v3 没留痕）。
        self._append_history(old_text, new_text, reason, result)
        self._save_state(last_applied_at=time.time(),
                         last_digest=result.to_digest, last_tag=result.tag)
        self._log(result, reason)
        return result

    def _append_history(self, old_text: str, new_text: str, reason: str,
                        result: "AmendResult") -> None:
        path = self.repo / "specs" / "eel-persona.history.jsonl"
        try:
            old_v = int(json.loads(old_text).get("version") or 0)
        except json.JSONDecodeError:
            old_v = 0
        try:
            new_v = int(json.loads(new_text).get("version") or 0)
        except json.JSONDecodeError:
            new_v = 0
        entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                 "from_version": old_v, "to_version": new_v,
                 "from_digest": result.from_digest,
                 "to_digest": result.to_digest,
                 "reason": f"[amend] {reason}"[:200],
                 "commit": result.commit, "tag": result.tag}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # ---- 回退 ----
    def revert(self, digest: str = "", reason: str = "回退修正") -> str:
        """从快照恢复设定并再提交一次。返回 commit 或错误信息。"""
        target = self.repo / AMENDABLE[0]
        if digest:
            snapshot = self.snapshots / f"{digest}.json"
        else:
            # 没指定就用**最新**快照：state 里的字段可能没写全，
            # 不能把回退能力押在它上面。
            existing = sorted(self.snapshots.glob("*.json"),
                              key=lambda p: p.stat().st_mtime)
            snapshot = existing[-1] if existing else None
        if snapshot is None or not Path(snapshot).exists():
            return "找不到快照，无法回退"

        target.write_text(Path(snapshot).read_text(encoding="utf-8"),
                          encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "-c", "user.name=EEL Supervisor",
             "-c", "user.email=supervisor@local", "commit", "-m",
             f"revert: {reason}\n\nrestored: {Path(snapshot).name}")
        return _git(self.repo, "rev-parse", "--short", "HEAD").strip()

    # ---- 账本 ----
    def _log(self, result: AmendResult, reason: str) -> None:
        path = self.repo / "runs" / "amend-ledger.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "applied": result.applied, "reason": reason,
                "from": result.from_digest, "to": result.to_digest,
                "snapshot": result.snapshot, "tag": result.tag,
                "commit": result.commit, "blockers": result.blockers,
                "reviews": result.reviews,
            }, ensure_ascii=False) + "\n")


def _parse_verdict(raw: str) -> dict[str, Any]:
    text = raw or ""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return {"approve": False, "reason": "裁判输出不是 JSON"}
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {"approve": False, "reason": "裁判输出不是合法 JSON"}
    flag = data.get("approve")
    if isinstance(flag, str):
        flag = flag.strip().lower() in ("true", "yes", "1")
    return {"approve": flag is True,
            "reason": str(data.get("reason") or "")[:200]}


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    return (proc.stdout or "") + (proc.stderr or "")
