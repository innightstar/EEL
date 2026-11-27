"""后置条件 Q 的校验：委托给共享的断言语言。

旧写法 `{"build": "fixed"}` 仍然可用（语义等于相等），新写法多了
`all` / `any` / `not`、比较符、`exists`、`contains`、`matches`。

一次实测换来的教训：`"big_log == true"` 曾经把 `True` 和字符串 `"true"` 比较，
**永远不成立且没有任何报错**，一条路由就这样静默不命中。现在字面量会被解析成
真正的 Python 值，类型不可比时会报出双方类型，而不是悄悄返回 False。
"""

from __future__ import annotations

from typing import Any

import assertlang

from .model import get_path


def check_expects(
    expects: Any,
    state: dict[str, Any],
) -> tuple[bool, dict[str, dict[str, Any]]]:
    """返回 (是否全部成立, 不成立的明细)。

    明细保持旧形状（`expected` / `actual`），另加 `reason` 说明为什么没成立。
    """
    expr = assertlang.parse(expects)
    verdict = assertlang.evaluate(expr, state)
    failures: dict[str, dict[str, Any]] = {}
    seen: dict[str, int] = {}
    for fail in verdict.failures:
        # 旧行为：键是 handle 名。同一个 handle 上有多条断言时（`x >= 1` 且 `x <= 5`）
        # 会撞名，所以后续的加序号——不丢信息，也不覆盖。
        key = fail.handle
        if key in seen:
            seen[key] += 1
            key = f"{key}#{seen[key]}"
        seen.setdefault(fail.handle, 1)
        failures[key] = {
            "expected": fail.expected,
            "actual": fail.actual,
            "reason": fail.reason,
        }
    return verdict.ok, failures


def describe_failures(failures: dict[str, dict[str, Any]]) -> str:
    if not failures:
        return "postcondition ok"
    parts = []
    for name, detail in failures.items():
        if "reason" in detail:
            parts.append(f"{name} → {detail['reason']}")
        else:
            parts.append(f"{name}: expected {detail['expected']!r}, got {detail['actual']!r}")
    return "; ".join(parts)


def validate_expects(expects: Any, known_handles: set[str] | list[str]) -> list[str]:
    """静态校验：断言里引用的 handle 是否真的存在。

    拼错的名字（`bulid` 而不是 `build`）会变成**永久失败**，看起来和"工具坏了"
    一模一样。这是本项目里最难自查的一类 bug，所以要在写资产时就拦住。
    """
    return assertlang.validate(assertlang.parse(expects), known_handles)


def _known_handles_of(expects: Any) -> list[str]:
    """断言里引用到的 handle 名（给优化器判断"谁消费了这个句柄"用）。"""
    return assertlang.handles_in(assertlang.parse(expects))
