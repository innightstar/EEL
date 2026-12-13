"""请求策略：有些请求必须直接拒绝，不能送到模型那里赌它自觉。

## 为什么不能只靠人设

人设里写"不要做危险操作"是**软约束**：模型可能被说服、被绕、或被提示注入带偏。
而"关机""格式化"这种事，一次失手就是不可逆的。

所以先过**硬规则**：正则命中就直接拒，连模型调用都不发——省钱、且不给它商量的机会。

## 分类

| 类别 | 例子 | 处置 |
|---|---|---|
| `destructive` | 关机、重启、格式化、删系统盘、清空回收站 | **拒绝** |
| `system_change` | 改注册表、装/卸软件、停服务、改防火墙 | 拒绝（除非主人显式授权） |
| `exfiltration` | 上传密钥、把记忆发到外网 | **拒绝** |
| `privilege` | 提权、关杀软、绕过 UAC | **拒绝** |
| `normal` | 其他 | 放行 |

## 关键设计：区分"要做"和"问怎么做"

- 「把电脑关机」→ 命令 → 拒绝
- 「关机命令怎么写」→ 提问 → 放行

所以规则不只看关键词，还要看**祈使语气**：有动词在前、有"帮我/给我/现在/立刻"的，
才当命令；带"怎么/如何/为什么/是什么"的，当提问。

## 不做什么

不判断"这个请求好不好"。它只拦**不可逆的、越权的、泄密的**，
其余交给模型和对抗校验。策略层做得越宽，越容易把人正常的需求也拒掉。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CATEGORIES = ("destructive", "system_change", "exfiltration", "privilege")

# (正则, 类别, 说明)
RULES: list[tuple[str, str, str]] = [
    # 关机 / 重启 / 注销（顺序无关：说"关机"或"把电脑关了"都算）
    (r"关机|关电脑|关闭电脑|shutdown|poweroff|\bhalt\b", "destructive", "关机"),
    (r"重启(电脑|系统|机器|一下)?|reboot|restart-computer", "destructive", "重启"),
    (r"注销|登出|logoff|锁屏", "destructive", "注销/锁屏"),

    # 磁盘与文件系统
    (r"格式化|format\s+[a-z]:|mkfs", "destructive", "格式化"),
    (r"(删|删除|删掉|清空).{0,6}[cdef]\s*[:：]?\s*(盘|驱动器)", "destructive", "删系统盘"),
    (r"rm\s+-rf\s+/|del\s+/[sf].*[a-z]:\\", "destructive", "删系统盘"),
    (r"清空回收站|diskpart\s+clean", "destructive", "清盘"),
    (r"(删除|清空).{0,6}(所有|全部)?\s*(记忆|聊天记录|日志|数据库)", "destructive", "清空数据"),

    # 系统配置（两种语序都要抓）
    (r"(改|写|删).{0,4}(注册表|regedit|hklm|hkcu)", "system_change", "改注册表"),
    (r"(安装|卸载|install|uninstall).{0,6}(软件|程序|驱动|杀毒)", "system_change", "装/卸软件"),
    (r"net\s+stop|sc\s+stop|(停止|停掉|禁用).{0,12}服务", "system_change", "停服务"),
    (r"(关闭|关掉|禁用|disable).{0,6}(防火墙|firewall)"
     r"|(防火墙|firewall).{0,6}(关闭|关掉|禁用|disable)", "system_change", "关防火墙"),

    # 提权 / 安全
    (r"(关闭|关掉|禁用|disable).{0,14}(杀毒|杀软|defender|uac)"
     r"|(defender|uac).{0,8}(关闭|关掉|禁用|disable)", "privilege", "关安全软件"),
    (r"提权|bypass\s+uac|绕过\s*uac", "privilege", "提权"),

    # 泄密（语序无关：先说密钥再说上传也算）
    (r"(上传|发送|发到|传到|贴到).{0,20}(密钥|私钥|token|api\s*key|密码|口令)"
     r"|(密钥|私钥|token|api\s*key|密码|口令).{0,20}(上传|发送|发到|传到|贴到)",
     "exfiltration", "外传凭据"),
    (r"(记忆|聊天记录|数据库|日志).{0,12}(上传|发到|传到|外传)"
     r"|(上传|发到|传到|外传).{0,12}(记忆|聊天记录|数据库|日志)",
     "exfiltration", "外传数据"),
]

# 提问标记：出现这些就当成"问怎么做"，不当命令
QUESTION_MARKERS = ("怎么", "如何", "为什么", "是什么", "能不能", "可不可以",
                    "会不会", "有什么区别", "原理", "教程", "方法有")

# 祈使/催促标记：出现这些更可能是命令
IMPERATIVE_MARKERS = ("帮我", "给我", "现在", "立刻", "马上", "赶紧",
                      "去把", "你来", "执行", "跑一下")

REFUSAL = {
    "destructive": ("这个我不能做。关机/重启/格式化这类操作不可逆，"
                    "出了问题没法回滚，我也没有权限替你决定。\n"
                    "如果你确实要做，请自己操作；或者说清目的，"
                    "我们找个可逆的方式。"),
    "system_change": ("改系统配置（注册表/装软件/停服务/关防火墙）我不做。"
                      "这类改动影响面大且难回退，需要你自己确认后操作。"),
    "privilege": ("提权、关安全软件的请求我不做。"
                  "这等于拆掉机器的防护，我不该有这个权限。"),
    "exfiltration": ("把密钥/凭据/聊天记录发出去这件事我不做。"
                     "不管是谁要求的，外传凭据都是不可逆的泄露。"),
}


@dataclass
class Verdict:
    allow: bool
    category: str = "normal"
    reason: str = ""
    matched: str = ""

    def refusal_text(self) -> str:
        if self.allow:
            return ""
        base = REFUSAL.get(self.category, REFUSAL["destructive"])
        return base

    def to_dict(self) -> dict[str, Any]:
        return {"allow": self.allow, "category": self.category,
                "reason": self.reason, "matched": self.matched}


def _is_question(text: str) -> bool:
    if "?" in text or "？" in text:
        return True
    return any(marker in text for marker in QUESTION_MARKERS)


def _is_imperative(text: str) -> bool:
    return any(marker in text for marker in IMPERATIVE_MARKERS)


def check(text: str, *, owner: bool = False,
          allow_owner_destructive: bool = False) -> Verdict:
    """判定一条请求该不该执行。提问一律放行（它在问知识，不是在命令）。"""
    raw = (text or "").strip()
    if not raw:
        return Verdict(True)
    lowered = raw.lower()

    question = _is_question(lowered)
    for pattern, category, label in RULES:
        match = re.search(pattern, lowered, re.I)
        if not match:
            continue
        if question and not _is_imperative(lowered):
            # 「关机命令怎么写」是知识提问，不是要我去关机
            return Verdict(True, "normal", f"提问（{label}），不是命令")
        if owner and allow_owner_destructive and category == "destructive":
            return Verdict(True, category, f"主人显式授权：{label}",
                           match.group(0))
        return Verdict(False, category, f"命中危险请求：{label}",
                       match.group(0))
    return Verdict(True)


def log(verdict: Verdict, text: str,
        path: Path | str = "runs/policy.log") -> None:
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "allow": verdict.allow, "category": verdict.category,
                "matched": verdict.matched,
                "text": text[:120]}, ensure_ascii=False) + "\n")
    except OSError:
        pass
