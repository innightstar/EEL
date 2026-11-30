"""DeepSeek Chat Completions 适配器：文本进、文本出。

**它不属于 EEL 核心。** `eel/feedback.py::ModelFeedback` 只接收一个 `call` 函数，
这里提供其中一种实现。换成 ACP 或平台内 subagent，只要签名一样就能替换。

密钥读取顺序：
1. 环境变量 `DEEPSEEK_API_KEY`
2. `$DSH_HOME/.credentials.yaml`（默认 `~/.dsh`）里的 `DEEPSEEK_API_KEY`

两种方式都不会把密钥写进仓库。
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_MODEL = "deepseek-chat"
DEFAULT_BASE = "https://api.deepseek.com"


def load_key() -> str:
    """取密钥。找不到就抛错——不要在无密钥时静默降级。"""
    key = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
    if key:
        return key

    home = os.environ.get("DSH_HOME") or str(Path.home() / ".dsh")
    path = Path(home) / ".credentials.yaml"
    if not path.exists():
        raise RuntimeError(
            f"没有找到 DEEPSEEK_API_KEY：既没有环境变量，也没有 {path}")
    text = path.read_text(encoding="utf-8", errors="replace")
    match = re.search(r"DEEPSEEK_API_KEY\s*:\s*(\S+)", text)
    if not match:
        raise RuntimeError(f"{path} 里没有 DEEPSEEK_API_KEY")
    return match.group(1).strip()


@dataclass
class Stats:
    """调用记账。RPC 层的价值之一就是这些数能拿回来。"""

    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0
    last_error: str = ""

    def add(self, prompt: int, completion: int, seconds: float) -> None:
        self.calls += 1
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.seconds += seconds

    def describe(self) -> str:
        avg = self.seconds / self.calls if self.calls else 0.0
        return (f"调用 {self.calls} 次，prompt {self.prompt_tokens} / "
                f"completion {self.completion_tokens} tokens，"
                f"总耗时 {self.seconds:.1f}s（平均 {avg:.1f}s/次）")


@dataclass
class Caller:
    """可调用的适配器本体。`__call__(prompt) -> text`，与 `ModelFeedback` 对齐。"""

    model: str = DEFAULT_MODEL
    base_url: str = DEFAULT_BASE
    temperature: float = 0.0
    timeout: float = 90.0
    retries: int = 2
    api_key: str = ""
    stats: Stats = field(default_factory=Stats)

    def __post_init__(self) -> None:
        if not self.api_key:
            self.api_key = load_key()

    def __call__(self, prompt: str) -> str:
        body = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": self.temperature,
            "stream": False,
        }).encode()

        last: Exception | None = None
        for attempt in range(self.retries + 1):
            started = time.time()
            req = urllib.request.Request(self.base_url.rstrip("/") + "/chat/completions",
                                         data=body, method="POST")
            req.add_header("content-type", "application/json")
            req.add_header("authorization", f"Bearer {self.api_key}")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = exc.read()[:200].decode("utf-8", "replace")
                self.stats.last_error = f"HTTP {exc.code}: {detail}"
                # 4xx（除 429）重试没有意义
                if exc.code != 429 and exc.code < 500:
                    raise RuntimeError(self.stats.last_error) from exc
                last = exc
            except (urllib.error.URLError, TimeoutError) as exc:
                self.stats.last_error = f"{type(exc).__name__}: {exc}"
                last = exc
            else:
                elapsed = time.time() - started
                usage = payload.get("usage") or {}
                self.stats.add(int(usage.get("prompt_tokens") or 0),
                               int(usage.get("completion_tokens") or 0), elapsed)
                choices = payload.get("choices") or []
                if not choices:
                    raise RuntimeError(f"响应里没有 choices：{str(payload)[:200]}")
                return str(choices[0].get("message", {}).get("content") or "")
            time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"调用失败：{self.stats.last_error}") from last


def make_caller(**kwargs) -> Caller:
    return Caller(**kwargs)
