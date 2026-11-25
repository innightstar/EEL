"""后置条件校验。

资产 = `{P} flow {Q}` 三元组：
- P = entry（入口条件）
- 流 = action
- Q = expects（后置条件）

Q 的价值在于它让"误进"和"工具假成功"变成**可见的**：

- 入口条件过松时，P 成立了但 Q 不成立 → 立刻暴露，而不是静默往下走。
- 工具返回 ok 但状态没变（真实系统里极常见：命令 exit 0 但产物是旧的）→
  Q 不成立。没有 Q 的话，这种失败在 trace 里和成功长得一模一样。

约定：`expects` 是 `{状态句柄: 期望值}`。骨架用严格相等；正式实现应复用
precondition 的谓词 DSL，支持区间与集合成员。
"""

from __future__ import annotations

from typing import Any

from .model import get_path


def check_expects(
    expects: dict[str, Any],
    state: dict[str, Any],
) -> tuple[bool, dict[str, dict[str, Any]]]:
    """返回 (是否全部成立, 不成立的明细)。"""
    failures: dict[str, dict[str, Any]] = {}
    for handle, expected in expects.items():
        actual = get_path(state, handle)
        if actual != expected:
            failures[handle] = {"expected": expected, "actual": actual}
    return (not failures), failures


def describe_failures(failures: dict[str, dict[str, Any]]) -> str:
    if not failures:
        return "postcondition ok"
    parts = [
        f"{h}: expected {v['expected']!r}, got {v['actual']!r}"
        for h, v in failures.items()
    ]
    return "; ".join(parts)
