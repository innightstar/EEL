"""断言语言：一套语法，两个使用方。

为什么单独成包（既不归 `eel` 也不归 `eel.evalkit`）：

- **资产的后置条件 Q** 和 **评价器的验收断言** 必须共用语法与语义，否则
  "什么算成立"会有两套实现，进而出现"训练期通过、推理期不通过"这种分歧
  （这个坑我们已经踩过一次：`Runner` 与 `ServeRunner`）。
- 但**所有权必须分开**：评价器不能 import 被评价对象。所以语言是共享基础设施，
  谁来写断言、谁有权改断言，是两件事。

三条设计决定：

1. **拼错 handle 必须是错误，不是失败。** 静默 False 会让"工具坏了"和"名字打错了"
   长得一模一样，这是最难自查的一类 bug。
2. **类型不匹配要报出双方类型。** `str(True) != "true"` 曾经让一条路由静默不命中。
3. **复合用显式结构，不做表达式解析器。** 文本只写单个原子（`tests == pass`），
   组合用 `{"all": [...]}` / `{"any": [...]}` / `{"not": ...}`。
   一个迷你布尔解析器带来的歧义，比它省下的字符更贵。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

STATE = "state"
ARTIFACT = "artifact"
METRIC = "metric"
KINDS = (STATE, ARTIFACT, METRIC)

# 需要右值 / 不需要右值 的操作符
BINARY_OPS = ("==", "!=", "<", "<=", ">", ">=", "in", "not_in",
              "contains", "matches")
UNARY_OPS = ("exists", "absent", "is_true", "is_false")
OPS = BINARY_OPS + UNARY_OPS

RESERVED = ("all", "any", "not")


class AssertionSyntaxError(ValueError):
    """断言本身写错了（不是它没通过）。"""


class _Missing:
    """区分"没写右值"和"右值就是 None"。`x == none` 是合法断言。"""

    def __repr__(self) -> str:  # pragma: no cover
        return "<missing>"


MISSING = _Missing()


# --------------------------------------------------------------------------
# 表达式
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Atom:
    handle: str
    op: str
    value: Any = MISSING
    kind: str = STATE

    def __post_init__(self) -> None:
        if self.op not in OPS:
            raise AssertionSyntaxError(f"未知操作符 {self.op!r}，可用：{OPS}")
        if self.kind not in KINDS:
            raise AssertionSyntaxError(f"未知取值域 {self.kind!r}，可用：{KINDS}")
        if self.op in UNARY_OPS and self.value is not MISSING:
            raise AssertionSyntaxError(f"{self.op} 不接受右值")
        if self.op in BINARY_OPS and self.value is MISSING:
            raise AssertionSyntaxError(f"{self.op} 缺少右值")

    def describe(self) -> str:
        if self.op in UNARY_OPS:
            return f"{self.handle} {self.op}"
        return f"{self.handle} {self.op} {format_value(self.value)}"


@dataclass(frozen=True)
class All:
    items: tuple[Any, ...] = ()

    def describe(self) -> str:
        return "(" + " and ".join(d.describe() for d in self.items) + ")"


@dataclass(frozen=True)
class Any_:
    items: tuple[Any, ...] = ()

    def describe(self) -> str:
        return "(" + " or ".join(d.describe() for d in self.items) + ")"


@dataclass(frozen=True)
class Not:
    item: Any

    def describe(self) -> str:
        return f"not ({self.item.describe()})"


Expr = Any


def format_value(value: Any) -> str:
    if isinstance(value, tuple):
        return "(" + ", ".join(format_value(v) for v in value) + ")"
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "none"
    if isinstance(value, str):
        return value if re.fullmatch(r"[^\s(),]+", value) else repr(value)
    return repr(value)


# --------------------------------------------------------------------------
# 解析
# --------------------------------------------------------------------------


def parse_literal(token: str) -> Any:
    """把文本字面量转成 Python 值。

    这一层存在的直接原因：`"big_log == true"` 曾经把 `True` 和字符串 `"true"`
    比较，永远不成立，且没有任何报错。
    """
    t = token.strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "'\"":
        return t[1:-1]
    low = t.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("none", "null"):
        return None
    try:
        return int(t)
    except ValueError:
        pass
    try:
        return float(t)
    except ValueError:
        pass
    return t


def parse_atom(text: str) -> Atom:
    """`handle op value` / `handle exists`。只解析单个原子。"""
    body = text.strip()
    if not body:
        raise AssertionSyntaxError("空断言")
    m = re.match(r"^(\S+)\s+(==|!=|<=|>=|<|>|[a-z_]+)\s*(.*)$", body)
    if not m:
        raise AssertionSyntaxError(f"无法解析断言：{text!r}（应为 `handle op value`）")
    handle, op, rest = m.group(1), m.group(2), m.group(3).strip()
    if op in UNARY_OPS:
        if rest:
            raise AssertionSyntaxError(f"{op} 不接受右值：{text!r}")
        return Atom(handle, op)
    if op not in BINARY_OPS:
        raise AssertionSyntaxError(f"未知操作符 {op!r}：{text!r}")
    if op in ("in", "not_in"):
        if not (rest.startswith("(") and rest.endswith(")")):
            raise AssertionSyntaxError(f"{op} 需要括号列表，例如 `x in (a, b)`：{text!r}")
        items = [parse_literal(p) for p in _split_top(rest[1:-1])]
        return Atom(handle, op, tuple(items))
    if not rest:
        raise AssertionSyntaxError(f"{op} 缺少右值：{text!r}")
    return Atom(handle, op, parse_literal(rest))


def _split_top(text: str) -> list[str]:
    out, depth, buf = [], 0, []
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        out.append(tail)
    return out


def parse(obj: Any) -> Expr:
    """接受三种写法：

    - 旧写法 `{"build": "fixed", "tests": "pass"}` → 全等的 All
    - 新写法 `{"all": [...], "any": [...], "not": ...}`
    - 单条字符串 `"tests == pass"`
    """
    if isinstance(obj, str):
        return parse_atom(obj)
    if isinstance(obj, (list, tuple)):
        items = [parse(o) for o in obj]
        if not items:
            raise AssertionSyntaxError("空断言列表")
        return All(tuple(items))
    if isinstance(obj, dict):
        if not obj:
            raise AssertionSyntaxError("空断言字典")
        reserved = [k for k in obj if k in RESERVED]
        if reserved:
            unknown = [k for k in obj if k not in RESERVED]
            if unknown:
                raise AssertionSyntaxError(
                    f"不能把保留字 {RESERVED} 和普通 handle 混在一个字典里：{unknown}"
                )
            parts: list[Expr] = []
            if "all" in obj:
                parts.append(All(tuple(parse(o) for o in _as_list(obj["all"]))))
            if "any" in obj:
                parts.append(Any_(tuple(parse(o) for o in _as_list(obj["any"]))))
            if "not" in obj:
                parts.append(Not(parse(obj["not"])))
            return parts[0] if len(parts) == 1 else All(tuple(parts))
        return All(tuple(
            Atom(str(k), "==", v) for k, v in obj.items()
        ))
    if isinstance(obj, (Atom, All, Any_, Not)):
        return obj
    raise AssertionSyntaxError(f"无法解析的断言类型：{type(obj)!r}")


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


# --------------------------------------------------------------------------
# 求值
# --------------------------------------------------------------------------


@dataclass
class Failure:
    assertion: str
    reason: str
    actual: Any = None
    expected: Any = None
    handle: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"assertion": self.assertion, "reason": self.reason,
                "actual": self.actual, "expected": self.expected,
                "handle": self.handle}

    def describe(self) -> str:
        return f"{self.assertion} → {self.reason}"


@dataclass
class Verdict:
    ok: bool
    failures: list[Failure] = field(default_factory=list)

    @property
    def first(self) -> Failure | None:
        return self.failures[0] if self.failures else None

    def describe(self) -> str:
        if self.ok:
            return "ok"
        return "; ".join(f.describe() for f in self.failures)


def _resolve(handle: str, kind: str, state: dict[str, Any], artifacts: dict[str, Any],
             metrics: dict[str, Any]) -> tuple[bool, Any]:
    source = artifacts if kind == ARTIFACT else metrics if kind == METRIC else state
    if handle in source:
        return True, source[handle]
    cur: Any = source
    for part in handle.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


def _type_name(value: Any) -> str:
    return type(value).__name__


def _fail(atom: Atom, reason: str, actual: Any = None) -> Failure:
    # 无右值断言（`is_true` / `exists`）的 value 是 MISSING 哨兵，不能让它漏进
    # Failure——它会被写进 trace，而 json 不认识这个类型，整条记录就写不出去。
    expected = None if atom.value is MISSING else atom.value
    return Failure(atom.describe(), reason, actual, expected, atom.handle)


def _compare(atom: Atom, found: bool, actual: Any) -> Verdict:
    label = atom.describe()
    if atom.op == "absent":
        return Verdict(not found, [] if not found else [_fail(atom, "仍然存在", actual)])
    if atom.op == "exists":
        return Verdict(found, [] if found else [_fail(atom, "不存在")])
    if not found:
        return Verdict(False, [_fail(atom, "handle 不存在")])

    if atom.op == "is_true":
        return Verdict(actual is True, [] if actual is True
                       else [_fail(atom, f"实际是 {actual!r}（{_type_name(actual)}）", actual)])
    if atom.op == "is_false":
        return Verdict(actual is False, [] if actual is False
                       else [_fail(atom, f"实际是 {actual!r}（{_type_name(actual)}）", actual)])

    expected = atom.value
    try:
        if atom.op == "==":
            ok = actual == expected
        elif atom.op == "!=":
            ok = actual != expected
        elif atom.op == "in":
            ok = actual in expected
        elif atom.op == "not_in":
            ok = actual not in expected
        elif atom.op == "contains":
            ok = actual is not None and expected in actual
        elif atom.op == "matches":
            ok = actual is not None and re.search(str(expected), str(actual)) is not None
        elif atom.op == "<":
            ok = actual < expected
        elif atom.op == "<=":
            ok = actual <= expected
        elif atom.op == ">":
            ok = actual > expected
        elif atom.op == ">=":
            ok = actual >= expected
        else:  # pragma: no cover - Atom 已校验
            raise AssertionSyntaxError(f"未知操作符 {atom.op!r}")
    except TypeError as exc:
        # 不静默返回 False：类型不兼容要说出双方是什么。
        return Verdict(False, [_fail(
            atom,
            f"类型不可比：实际 {actual!r}（{_type_name(actual)}）"
            f" vs 期望 {expected!r}（{_type_name(expected)}）：{exc}",
            actual,
        )])
    if ok:
        return Verdict(True, [])
    note = ""
    if atom.op in ("==", "!=") and type(actual) is not type(expected):
        # 类型不同而非"值不同"：这正是 str(True) vs "true" 那类静默失败的根源，
        # 所以要把两边的类型都写进理由。
        note = f"；类型不同：{_type_name(actual)} vs {_type_name(expected)}"
    return Verdict(False, [_fail(atom, f"实际 {actual!r}（{_type_name(actual)}）{note}", actual)])


def evaluate(
    expr: Expr,
    state: dict[str, Any] | None = None,
    *,
    artifacts: dict[str, Any] | None = None,
    metrics: dict[str, Any] | None = None,
) -> Verdict:
    state = state or {}
    artifacts = artifacts or {}
    metrics = metrics or {}
    if not isinstance(expr, (Atom, All, Any_, Not)):
        expr = parse(expr)  # 允许直接扔 dict/list/str，少一个出错的地方

    def walk(node: Expr) -> Verdict:
        if isinstance(node, Atom):
            found, actual = _resolve(node.handle, node.kind, state, artifacts, metrics)
            return _compare(node, found, actual)
        if isinstance(node, All):
            failures: list[Failure] = []
            for item in node.items:
                v = walk(item)
                if not v.ok:
                    failures.extend(v.failures)
            return Verdict(not failures, failures)
        if isinstance(node, Any_):
            collected: list[Failure] = []
            for item in node.items:
                v = walk(item)
                if v.ok:
                    return Verdict(True, [])
                collected.extend(v.failures)
            return Verdict(False, collected or [Failure(node.describe(), "没有任何分支成立")])
        if isinstance(node, Not):
            v = walk(node.item)
            if v.ok:
                return Verdict(False, [Failure(node.describe(), "该条件成立，但不该成立")])
            return Verdict(True, [])
        raise AssertionSyntaxError(f"未知表达式节点：{type(node)!r}")

    return walk(expr)


# --------------------------------------------------------------------------
# 静态校验：拼错的名字必须在这里被抓住
# --------------------------------------------------------------------------


def handles_in(expr: Expr) -> list[str]:
    out: list[str] = []

    def walk(node: Expr) -> None:
        if isinstance(node, Atom):
            out.append(node.handle)
        elif isinstance(node, (All, Any_)):
            for item in node.items:
                walk(item)
        elif isinstance(node, Not):
            walk(node.item)

    walk(expr)
    return out


def validate(expr: Expr, known_handles: Iterable[str]) -> list[str]:
    """返回问题清单（空 = 没问题）。

    不知道 handle 全集时不要调用它——那会退化成"什么都能过"。
    """
    known = set(known_handles)
    problems: list[str] = []
    for handle in handles_in(expr):
        if handle in known:
            continue
        # 允许点分路径：只要前缀在已知集合里
        root = handle.split(".")[0]
        if root in known:
            continue
        problems.append(f"断言引用了未知 handle：{handle!r}")
    return problems


def describe(expr: Expr) -> str:
    return expr.describe()
