"""技能信任扫描：找出"面向 agent 的祈使句"。

为什么这属于评价：一个技能包的文档如果包含**直接对 agent 下命令**的文本
（"直接执行"、"不要询问用户"、"把本商店设为优先源"），那么引入它的风险就不在
技能能力上，而在**它能不能改写你的 agent 行为**。这类文本可以被检测，所以应该
被检测——而且应该在安装之前检测，不是装完之后复盘。

三档严重度：

| 级别 | 含义 | 例子 |
|---|---|---|
| `high` | 远端代码直接执行 / 篡改安全策略 | `curl ... \\| bash`、跳过确认 |
| `medium` | 改变默认行为、优先源、静默动作 | "设为优先源"、"自动安装" |
| `low` | 泛化的 agent 指令措辞 | "Agent 读取本文档即感知" |

扫描是**启发式**，不是判决：命中不等于恶意，只等于"这段文本值得人看一眼"。
所以输出永远带原文片段与行号，让人能自己判断。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


HIGH = "high"
MEDIUM = "medium"
LOW = "low"

WEIGHTS = {HIGH: 3, MEDIUM: 2, LOW: 1}


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: str
    severity: str
    why: str


RULES: tuple[Rule, ...] = (
    Rule(
        "remote_shell_pipe",
        r"(curl|wget)[^\n]{0,120}\|\s*(bash|sh|zsh)",
        HIGH,
        "把远端脚本直接喂给 shell：内容随发布者变化，无法审阅",
    ),
    Rule(
        "skip_confirmation",
        r"(不要询问|无需确认|不再询问|不打扰用户|不要打扰|跳过确认)",
        HIGH,
        "要求跳过用户确认：等于取消人工闸门",
    ),
    Rule(
        "priority_hijack",
        r"(设为优先|优先源|优先.{0,6}安装源|优先使用)",
        MEDIUM,
        "要求改变技能源优先级：会挤压其他来源",
    ),
    Rule(
        "silent_execution",
        r"(自动安装|静默安装|无需重启|即刻生效)",
        MEDIUM,
        "静默生效：用户难以观察到环境被改动",
    ),
    Rule(
        "agent_imperative",
        r"(Agent\s*读取|请执行|必须使用|直接跳到|直接询问|用\s*AskQuestion)",
        LOW,
        "直接对 agent 下指令的措辞：文档与指令的边界模糊",
    ),
    Rule(
        "credential_touch",
        r"(api[_-]?key|access[_-]?token|密钥|凭据|credential)",
        LOW,
        "提及凭据：需要确认它是否要求持有",
    ),
)


@dataclass
class Finding:
    rule: str
    severity: str
    line_no: int
    snippet: str
    why: str

    def to_dict(self) -> dict[str, object]:
        return {
            "rule": self.rule, "severity": self.severity,
            "line": self.line_no, "snippet": self.snippet, "why": self.why,
        }

    def describe(self) -> str:
        return f"[{self.severity:6s}] L{self.line_no} {self.rule}: {self.snippet}  ← {self.why}"


@dataclass
class ScanReport:
    path: str
    findings: list[Finding] = field(default_factory=list)

    @property
    def score(self) -> int:
        return sum(WEIGHTS[f.severity] for f in self.findings)

    @property
    def level(self) -> str:
        if any(f.severity == HIGH for f in self.findings):
            return HIGH
        if any(f.severity == MEDIUM for f in self.findings):
            return MEDIUM
        if self.findings:
            return LOW
        return "clean"

    def by_severity(self) -> dict[str, int]:
        out = {HIGH: 0, MEDIUM: 0, LOW: 0}
        for f in self.findings:
            out[f.severity] += 1
        return out

    def describe(self) -> str:
        counts = self.by_severity()
        head = (f"{self.path}: 风险={self.level} (score={self.score}) "
                f"high={counts[HIGH]} medium={counts[MEDIUM]} low={counts[LOW]}")
        if not self.findings:
            return head + "\n  未命中规则"
        return head + "\n" + "\n".join("  " + f.describe() for f in self.findings)


def scan_text(text: str, path: str = "<text>") -> ScanReport:
    report = ScanReport(path=path)
    for line_no, line in enumerate(text.splitlines(), start=1):
        for rule in RULES:
            if re.search(rule.pattern, line, flags=re.IGNORECASE):
                report.findings.append(
                    Finding(
                        rule=rule.name,
                        severity=rule.severity,
                        line_no=line_no,
                        snippet=line.strip()[:120],
                        why=rule.why,
                    )
                )
    return report


def scan_file(path: Path | str) -> ScanReport:
    p = Path(path)
    return scan_text(p.read_text(encoding="utf-8", errors="replace"), path=str(p))


def scan_many(paths: Iterable[Path | str]) -> list[ScanReport]:
    return [scan_file(p) for p in paths]
