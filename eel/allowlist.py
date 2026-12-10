"""白名单：只让指定的人/群跟 bot 说话。

## 为什么默认是"全拒"

白名单的第一原则是**失败要安全**：配置写错、文件读不到、字段名拼错时，
正确行为是"谁都不回"，而不是"谁都能回"。所以：

- 空配置 = 拒绝所有人（不是放行所有人）；
- 解析失败 = 拒绝（并把原因记下来），不静默放行；
- 要放行所有人，必须显式写 `"*"`。

## 为什么拒绝时不回一句"你没权限"

群里回"无权限"会：① 暴露 bot 存在；② 被别的机器人当输入，可能形成循环。
所以默认**静默忽略**，只在统计里记数；需要时用 `notify_denied` 打开一句提示。

## 配置形态

```json
{"users": [123456], "groups": [789012, 345678]}
```

`"*"` 可以出现在任一列表里，表示该范围全放行。
私聊看 `users`，群聊看 `groups`——**群放行不代表群里任何人都能私聊 bot**。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ALL = "*"


@dataclass
class AllowList:
    users: set[int] = field(default_factory=set)
    groups: set[int] = field(default_factory=set)
    allow_all: bool = False
    source: str = "（未配置）"

    # ---- 构造 ----
    @classmethod
    def from_config(cls, raw: dict[str, Any], source: str = "") -> "AllowList":
        def parse(key: str) -> tuple[set[int], bool]:
            values = raw.get(key) or []
            if isinstance(values, (int, str)):
                values = [values]
            out: set[int] = set()
            star = False
            for v in values:
                if str(v).strip() == ALL:
                    star = True
                    continue
                try:
                    out.add(int(str(v).strip()))
                except (TypeError, ValueError):
                    # 拼错就拒——不猜用户本来想写什么
                    raise ValueError(f"{key} 里有非法 id：{v!r}") from None
            return out, star

        users, user_all = parse("users")
        groups, group_all = parse("groups")
        return cls(users=users, groups=groups,
                   allow_all=bool(raw.get("allow_all")) or user_all or group_all,
                   source=source)

    @classmethod
    def from_file(cls, path: Path | str) -> "AllowList":
        target = Path(path)
        raw = json.loads(target.read_text(encoding="utf-8"))
        return cls.from_config(raw, source=str(target))

    # ---- 解析来源（优先级可测，不埋在命令行解析里）----
    @classmethod
    def resolve(cls, *, users: str = "", groups: str = "",
                file: str = "", default_file: str = "") -> "AllowList":
        """按优先级取配置：命令行 users/groups > --allow-file > 默认文件 > 空（全拒）。

        顺序是刻意的：**最具体的覆盖最泛化的**。临时的 `--allow-users` 不该被
        仓库里的默认文件盖掉，否则调试时会怀疑人生。
        """
        explicit = [x for x in (users or "").split(",") if x.strip()] + \
                   [x for x in (groups or "").split(",") if x.strip()]
        if explicit:
            return cls.from_config(
                {"users": [x for x in (users or "").split(",") if x.strip()],
                 "groups": [x for x in (groups or "").split(",") if x.strip()]},
                source="命令行")
        for candidate in (file, default_file):
            if candidate and Path(candidate).exists():
                return cls.from_file(candidate)
        return cls(source="未配置")

    # ---- 判定 ----
    def allows(self, incoming) -> tuple[bool, str]:
        """返回 (是否放行, 原因)。原因用于日志与统计，不发给用户。"""
        if self.allow_all:
            return True, "allow_all"
        if incoming.scope == "group":
            key, label = self.groups, "群"
        else:
            key, label = self.users, "用户"
        if incoming.peer_id in key:
            return True, f"{label}白名单"
        if not key:
            return False, f"{label}白名单为空（默认全拒）"
        return False, f"{label} {incoming.peer_id} 不在白名单"

    def describe(self) -> str:
        if self.allow_all:
            return "全放行（allow_all）"
        users = "、".join(str(u) for u in sorted(self.users)) or "（空=全拒）"
        groups = "、".join(str(g) for g in sorted(self.groups)) or "（空=全拒）"
        return f"用户：{users}；群：{groups}　来源：{self.source}"
