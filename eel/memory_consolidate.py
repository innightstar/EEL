"""记忆整理：把同义记录合并成一条规范的。

## 合并的三步

1. **归一**：按 schema 2 算出规范 key（人物以 QQ 为主体）
2. **分组**：同 key 的多条 → 只留一条（置信度高、内容长、非模糊优先）
3. **落地**：写一条新记录，把旧的标 `superseded_by`（不删，可追溯）

## 不做什么

- **不删记录**：只追加 + 标记，历史永远能查
- **不跨 scope 合并**：群是群、私聊是私聊，那是隔离边界
- **不合并不同 kind**：`pref` 和 `fact` 是两种东西
- **不硬猜模糊记录**：认不出的原样保留，报告里列出来
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .memory import Memory, MemoryStore, _similar
from .memory_schema import canonical_key, is_fuzzy, normalise, parse_key


@dataclass
class Group:
    key: str
    kind: str
    records: list[Memory] = field(default_factory=list)

    @property
    def keeper(self) -> Memory:
        """留哪条：非模糊 > 置信度高 > 内容长 > 新。"""
        def rank(memory: Memory) -> tuple:
            return (0 if is_fuzzy(memory.to_dict()) else 1,
                    memory.confidence,
                    len(memory.value),
                    memory.created_at)

        return max(self.records, key=rank)


@dataclass
class Plan:
    groups: list[Group] = field(default_factory=list)
    fuzzy: list[Memory] = field(default_factory=list)
    unchanged: list[Memory] = field(default_factory=list)

    @property
    def merges(self) -> list[Group]:
        return [g for g in self.groups if len(g.records) > 1]

    def render(self) -> str:
        lines = [f"整理计划：分组 {len(self.groups)}，需要合并 {len(self.merges)}，"
                 f"模糊 {len(self.fuzzy)}，已规范 {len(self.unchanged)}"]
        for group in self.merges[:12]:
            keep = group.keeper
            lines.append(f"  {group.key}（{len(group.records)} → 1）")
            lines.append(f"      保留：{keep.value[:60]} "
                         f"(conf {keep.confidence})")
            for memory in group.records:
                if memory.id != keep.id:
                    lines.append(f"      合并：{memory.value[:50]} "
                                 f"(conf {memory.confidence})")
        return "\n".join(lines)


def _person_aliases(memories: list[Memory]) -> dict[str, str]:
    """从已有的 person 记录里抽出「昵称 → QQ」。

    person/2651208410 的值里写着「伟大的天空霸主--天火魔龙 菲尔摩杰格」，
    拆出末尾那段当别名，用来把没有 QQ 的旧记录归位。
    """
    import re

    mapping: dict[str, str] = {}
    for memory in memories:
        parts = parse_key(memory.key)
        if not parts or parts.type != "person" or not parts.subject.isdigit():
            continue
        text = memory.value
        for match in re.findall(r"[\u4e00-\u9fffA-Za-z0-9·]{2,12}", text):
            if match.isdigit():
                continue
            mapping[match] = parts.subject
        tail = text.split("--")[-1]
        tail = re.split(r"[」，。；\s]", tail)[0]
        if len(tail) >= 2:
            mapping[tail] = parts.subject
    return {k: v for k, v in mapping.items() if len(k) >= 2}


def build_plan(store: MemoryStore, scope: str,
               threshold: float = 0.55) -> Plan:
    """并查集：同 kind 且（key 相同 或 内容相似）就连边，连通块即一组。

    只按 key 合并是不够的——同一件事会以不同措辞写成不同 key
    （「夜航技术栈：Rust」「夜航使用 Rust 语言」），必须看内容。
    """
    plan = Plan()
    memories = store.active(scope)
    if not memories:
        return plan

    parent = list(range(len(memories)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    aliases = _person_aliases(memories)
    keys = []
    for memory in memories:
        key, _ = canonical_key(memory.to_dict())
        # 旧记录里没有 QQ 号，但提到了已知成员的名字 → 归到那个人身上
        # 别名归位只用在"这条记录本身就在说某个人"的情况：
        # 否则任何提到该成员的话题（三国杀、星布谷地）都会被并进人物档案，
        # 把不同事实搅成一团（实测踩过）。
        about_person = memory.kind == "entity" and any(
            marker in memory.key for marker in ("成员", "称呼", "身份", "用户"))
        if about_person and not key.startswith("person/"):
            for name, qq in aliases.items():
                if name and name in memory.value:
                    key = f"person/{qq}/资料"
                    break
        keys.append(key)
    for i in range(len(memories)):
        for j in range(i + 1, len(memories)):
            if memories[i].kind != memories[j].kind:
                continue
            # 只"key 相同"不足以合并：迁移后很多人物的属性都落到
            # person/<qq>/资料，硬并会把昵称、偏好、别的事实搅成一团。
            # 同 key 时放宽阈值，但仍要求内容有一定重合。
            if keys[i] == keys[j]:
                if _similar(memories[i].value, memories[j].value, 0.3):
                    union(i, j)
            elif _similar(memories[i].value, memories[j].value, threshold):
                union(i, j)

    grouped: dict[int, Group] = {}
    for index, memory in enumerate(memories):
        root = find(index)
        group = grouped.get(root)
        if group is None:
            group = Group(key=keys[index], kind=memory.kind)
            grouped[root] = group
        group.records.append(memory)
        if is_fuzzy(memory.to_dict()) and not parse_key(memory.key):
            plan.fuzzy.append(memory)

    for group in grouped.values():
        if len(group.records) == 1 and parse_key(group.records[0].key):
            plan.unchanged.append(group.records[0])
            continue
        plan.groups.append(group)
    return plan


def apply_plan(store: MemoryStore, scope: str, plan: Plan) -> dict[str, int]:
    """执行计划：每组写一条规范记录，旧的全部标 superseded_by。"""
    stats = {"merged": 0, "rewritten": 0, "kept": 0, "errors": 0}
    for group in plan.groups:
        keep = group.keeper
        record = normalise(keep.to_dict())
        record["key"] = group.key
        record["value"] = keep.value
        record["confidence"] = keep.confidence

        if len(group.records) == 1 and keep.key == group.key:
            stats["kept"] += 1
            continue

        if len(group.records) > 1:
            richest = max(group.records, key=lambda m: (not is_fuzzy(m.to_dict()),
                                                        len(m.value)))
            record["value"] = richest.value
            record["confidence"] = max(m.confidence for m in group.records)

        memory, errors = store.add(record, scope, source="consolidate",
                                   force=True)
        if errors:
            stats["errors"] += 1
            continue

        # 把旧记录标成"被这条覆盖"：只追加，不改历史文件
        path = store._path(scope)
        lines: list[str] = []
        for old in group.records:
            if old.id == memory.id:
                continue
            old.superseded_by = memory.id
            lines.append(json.dumps(old.to_dict(), ensure_ascii=False))
        if lines:
            with path.open("a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")

        if len(group.records) > 1:
            stats["merged"] += 1
        else:
            stats["rewritten"] += 1
    return stats


def scopes(root: Path) -> list[str]:
    return [p.stem for p in Path(root).glob("*.jsonl")]
