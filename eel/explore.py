"""自主探索：自己发现缺什么，自己去查，查完存下来。

## 为什么这是关键一步

现在的模式是"你问 → 它查 → 你等"。信息获取的快慢不取决于模型，取决于
**有没有人在问**。所以它学得慢，且学的都是我们关心的，不是它自己关心的。

这一层做三件事：

1. **找缺口**：从自画像的 `known_gaps`、低置信记忆、没答上来的问题里挑
2. **去查**：用 ACP 会话（它自带 web_search / web_fetch / 终端）
3. **存下来**：变成记忆 + 设定，下次直接能用

## 三条约束

| 约束 | 为什么 |
|---|---|
| **只在空闲时跑** | 有人在聊时插一堆后台任务，会抢会话和配额 |
| **预算上限** | 每小时最多 N 次；每次有超时，超时就算失败 |
| **必须带来源** | 没来源的结论不写库——这是 L0「不编造」的下游执行 |

## 缺口从哪来

- 自画像里明确写了"我不知道"的
- 记忆里 `confidence < 0.5` 的条目（它自己都没把握）
- 回复里出现"我不知道 / 没查到 / 无法验证"的提问（`record_gap` 抓）
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

PROMPT = """你缺这个知识，现在自己去补：

**缺口**：{topic}

要求：
1. 用你能用的工具（web_search / web_fetch 等）**实际查证**，不要凭记忆回答。
2. 只写你查到的、有来源的东西。查不到就说查不到。
3. 每条结论必须带来源 URL。
4. 结论要能脱离这次查询独立成立（不要写"根据这篇文章"）。

输出严格 JSON：
{{"findings": [
  {{"kind": "fact|entity|preference",
    "key": "短标签（<=40 字）",
    "value": "一句话结论（<=300 字）",
    "confidence": 0到1,
    "source_url": "来源链接"}}
], "gaps_left": ["这次还是没查清的，最多 3 条"],
  "summary": "一句话：我这次学到了什么"}}

如果完全查不到，findings 返回空数组，并在 gaps_left 里写原因。
"""


@dataclass
class Topic:
    text: str
    reason: str
    score: float = 0.5
    route: str = "web"           # memory / local / web

    def to_dict(self) -> dict[str, Any]:
        return {"topic": self.text, "reason": self.reason,
                "score": round(self.score, 2), "route": self.route}


# ---- 缺口分类：决定这个缺口该去哪问 ----

MEMORY_MARKERS = (
    "复查", "我之前说过", "我说过", "你之前说过", "你记不记得", "还记得",
    "记忆", "我叫什么", "你叫我", "我喜欢", "你记得", "之前聊过",
)

LOCAL_MARKERS = (
    "这台机器", "本机", "这台电脑", "c盘", "c 盘", "d盘", "d 盘", "目录",
    "文件夹", "装没装", "装在哪", "安装", "路径", "进程", "端口", "配置",
    "文件", "仓库结构", "桌面", "屏幕", "系统版本",
)


def classify_gap(text: str) -> str:
    """记忆类 / 本地类 / 外部知识类。

    - 记忆类：来自"我之前说过…""复查失败…" → **该问海马体，不该上网**
    - 本地类：问这台机器的事 → 该用终端/文件工具
    - 其他：默认上网查
    """
    raw = (text or "").strip().lower()
    if not raw:
        return "web"
    if any(marker in raw for marker in MEMORY_MARKERS):
        return "memory"
    if any(marker in raw for marker in LOCAL_MARKERS):
        return "local"
    return "web"


LOCAL_PROMPT = """你缺这个本机上的知识，现在自己去查：

**缺口**：{topic}

要求：
1. 这个问题答案在**这台机器**上。用终端/文件/桌面工具去查（列目录、看文件、
   检查进程/服务等），**不要上网搜**——网上没有。
2. 只写你实际查到的；查不到就直说查不到。
3. 每条结论带证据（命令或路径），`source_url` 字段里写 `local:<命令/路径>`。

输出严格 JSON：
{{"findings": [
  {{"kind": "fact", "key": "短标签（<=40 字）", "value": "一句话结论",
    "confidence": 0到1, "source_url": "local:检查方法"}}
], "gaps_left": ["还是没查清的，最多 3 条"], "summary": "一句话：我学到了什么"}}

如果完全查不到，findings 返回空数组，gaps_left 写原因。
"""


def prompt_for(route: str) -> str:
    """按路由选提示：本地类不许上网，外部知识类才用网页工具。"""
    if route == "local":
        return LOCAL_PROMPT
    return PROMPT


@dataclass
class Budget:
    max_per_hour: int = 4
    window_s: int = 3600
    max_tokens_per_hour: int = 200_000      # token 硬预算（成本侧）
    _hits: list[float] = field(default_factory=list)
    _tokens: list[tuple[float, int]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._hits = []

    def allow(self, now: float | None = None) -> bool:
        now = now or time.time()
        self._hits = [t for t in self._hits if now - t < self.window_s]
        self._tokens = [(t, n) for t, n in self._tokens
                        if now - t < self.window_s]
        if len(self._hits) >= self.max_per_hour:
            return False
        return self.tokens_left(now) > 0

    def tokens_left(self, now: float | None = None) -> int:
        now = now or time.time()
        self._tokens = [(t, n) for t, n in self._tokens
                        if now - t < self.window_s]
        used = sum(n for _, n in self._tokens)
        return max(0, self.max_tokens_per_hour - used)

    def charge(self, tokens: int, now: float | None = None) -> None:
        self._tokens.append((now or time.time(), max(0, int(tokens))))

    def record(self, now: float | None = None) -> None:
        self._hits.append(now or time.time())

    def remaining(self, now: float | None = None) -> int:
        now = now or time.time()
        self._hits = [t for t in self._hits if now - t < self.window_s]
        return max(0, self.max_per_hour - len(self._hits))




def _norm_topic(text: str) -> str:
    """归一化主题：去掉 key 前缀、空白和标点后比较内容。

    同一条知识在记忆里可能有两个 key（`天火魔龙 菲尔摩杰格` 与
    `topic/天火魔龙菲尔摩杰格`），不去前缀会被当成两个主题反复研究。
    """
    import re

    raw = str(text or "")
    raw = re.sub(r"(topic|fact|person|pref|constraint|entity)/[^：:]*",
                 "", raw)
    raw = re.sub(r"(topic|fact|person|pref|constraint|entity)/", "", raw)
    raw = raw.split("：", 1)[-1]
    raw = re.sub(r"[\s，。：:、；;,.!?！？「」『』（）()\[\]\"']", "", raw)
    return raw


def pick_topics(gaps: list[str], memories: list[dict[str, Any]],
                limit: int = 3,
                exclude: set[str] | list[str] | tuple[str, ...] = ()) -> list[Topic]:
    """挑要查的东西：缺口优先，其次低置信记忆。去重、限长。

    `exclude` 是最近研究过的主题——不排掉的话同一个词会被反复研究
    （实测：bot 连查了 3 次「你是fw吧」）。
    """
    seen: set[str] = {_norm_topic(item) for item in exclude}
    topics: list[Topic] = []

    for gap in gaps:
        text = (gap or "").strip()
        if len(text) < 4 or _norm_topic(text) in seen:
            continue
        seen.add(_norm_topic(text))
        topics.append(Topic(text=text, reason="自画像里的缺口", score=0.9,
                            route=classify_gap(text)))

    for record in memories:
        try:
            confidence = float(record.get("confidence") or 0.5)
        except (TypeError, ValueError):
            confidence = 0.5
        key = str(record.get("key") or "").strip()
        value = str(record.get("value") or "").strip()
        norm = _norm_topic(f"{key}：{value}")
        if (confidence >= 0.5 or not key or norm in seen
                or _norm_topic(key) in seen):
            continue
        # 已被覆盖的记录不是"缺口"；自己探索产生的低置信记忆也不再喂回自己
        # （之前这个循环让 Factur-X 之类的话题被反复研究了几百次）
        if record.get("superseded_by"):
            continue
        if str(record.get("source") or "") == "explore":
            continue
        seen.add(norm)
        seen.add(_norm_topic(key))
        topics.append(Topic(text=f"{key}：{value[:60]}",
                            reason=f"置信度低（{confidence:.1f}）",
                            score=0.5,
                            route=classify_gap(f"{key}：{value}")))
    topics.sort(key=lambda t: t.score, reverse=True)
    return topics[:limit]


def parse(raw: str) -> dict[str, Any]:
    text = raw or ""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return {"findings": [], "gaps_left": [], "summary": "",
                "error": "输出不是 JSON"}
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {"findings": [], "gaps_left": [], "summary": "",
                "error": "输出不是合法 JSON"}
    findings = []
    for item in data.get("findings") or []:
        if not isinstance(item, dict):
            continue
        source = str(item.get("source_url") or "").strip()
        if not (source.startswith("http") or source.startswith("local:")):
            continue                    # 没来源的结论不收
        findings.append({
            "kind": str(item.get("kind") or "fact"),
            "key": str(item.get("key") or "")[:40],
            "value": str(item.get("value") or "")[:300],
            "confidence": max(0.0, min(1.0,
                                      float(item.get("confidence") or 0.6))),
            "source_url": source,
        })
    return {"findings": findings,
            "gaps_left": [str(x)[:60] for x in
                          (data.get("gaps_left") or [])][:3],
            "summary": str(data.get("summary") or "")[:200]}


@dataclass
class Result:
    topic: str
    learned: int = 0
    findings: list[dict[str, Any]] = field(default_factory=list)
    gaps_left: list[str] = field(default_factory=list)
    summary: str = ""
    error: str = ""
    tokens_est: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"topic": self.topic, "learned": self.learned,
                "tokens_est": self.tokens_est,
                "summary": self.summary, "gaps_left": self.gaps_left,
                "error": self.error}


@dataclass
class Explorer:
    ask: Callable[[str], str]                 # 一次研究调用（ACP 会话）
    memory: Any = None                        # MemoryStore，可空
    lore: Any = None                          # Lorebook，可空
    review_conn: Any = None                   # SQLite 连接（复习队列），可空
    scope: str = "self"
    budget: Budget = field(default_factory=Budget)
    timeout_s: float = 180.0
    min_idle_s: float = 300.0
    can_learn: Any = None       # 回调：还有学习精力吗（行为层提供）
    on_learned: Any = None      # 学完之后的回调：扣学习精力
    idle_since: Callable[[], float] = field(default=lambda: 0.0)
    now: Callable[[], float] = field(default=time.time)
    log: Callable[[str], None] = print

    def idle_enough(self) -> bool:
        return (self.now() - self.idle_since()) >= self.min_idle_s

    def explore(self, topic: Topic, raw_dir: Path | str | None = None,
                ) -> Result:
        result = Result(topic=topic.text)
        if self.can_learn is not None:
            try:
                if not self.can_learn():
                    result.error = "学习精力不足"
                    self.log("[探索] 跳过：学习精力不足（累了）")
                    return result
            except Exception:
                pass
        if not self.budget.allow(self.now()):
            result.error = "预算用完"
            self.log(f"[探索] 跳过（预算用完）：{topic.text[:30]}")
            return result
        self.budget.record(self.now())
        self.log(f"[探索] 开始：{topic.text[:40]}（{topic.reason}）")
        started = self.now()
        try:
            raw = self.ask(prompt_for(topic.route).format(topic=topic.text))
        except Exception as exc:
            result.error = f"查询失败：{exc}"
            self.log(f"[探索] 失败：{exc}")
            return result
        elapsed = self.now() - started
        tokens = int(len(topic.text) / 1.5 + len(raw or "") / 1.5)
        result.tokens_est = tokens
        self.budget.charge(tokens, self.now())
        if raw_dir is not None:
            # 把原始输出存下来：解析失败时这是唯一能查的东西
            target = Path(raw_dir)
            target.mkdir(parents=True, exist_ok=True)
            (target / f"{int(self.now())}.txt").write_text(raw, encoding="utf-8")
        data = parse(raw)
        if data.get("error"):
            result.error = data["error"]
            return result

        for finding in data["findings"]:
            record = {"kind": finding["kind"], "key": finding["key"],
                      "value": finding["value"],
                      "confidence": finding["confidence"],
                      "name": finding["key"],
                      "aliases": [finding["source_url"]]}
            if self.memory is not None:
                memory, errors = self.memory.add(record, self.scope,
                                                 source="explore")
                if memory is not None and not errors:
                    result.learned += 1
                    if self.review_conn is not None:
                        try:
                            from .review import enqueue

                            enqueue(self.review_conn, memory.id,
                                    now=self.now())
                        except Exception:
                            pass
            if self.lore is not None:
                try:
                    self.lore.upsert("thing", finding["key"],
                                     name=finding["key"],
                                     attributes={"来源": finding["source_url"]},
                                     cognition=finding["value"],
                                     confidence=finding["confidence"],
                                     source="explore")
                except Exception:
                    pass
            result.findings.append(finding)

        result.gaps_left = data["gaps_left"]
        result.summary = data["summary"]
        if result.learned and self.on_learned is not None:
            try:
                self.on_learned(result)
            except Exception:
                pass
        self.log(f"[探索] 完成：{topic.text[:30]} → 学到 {result.learned} 条，"
                 f"耗时 {elapsed:.0f}s，约 {tokens} token"
                 f"（本小时剩 {self.budget.tokens_left(self.now())}）")
        return result


def record_gap(reply: str, question: str,
               path: Path | str = "runs/gaps.jsonl") -> bool:
    """回复里说"不知道/没查到"时，把这个问题记成缺口。"""
    markers = ("不知道", "不记得", "没查到", "无法验证", "没有依据", "查不到")
    if not any(marker in (reply or "") for marker in markers):
        return False
    if len((question or "").strip()) < 4:
        return False
    # 关于在场的人的对话性"不知道"（"不知道他怎么了""没收到）不是知识缺口，
    # 否则每个追问都会被当成待上网研究的缺口（实测污染过 gaps.jsonl）
    import re as _re

    if _re.search(r"不知道[他她你]|没收到", reply or ""):
        return False
    if _re.search(r"(你|他|她)怎么了", question or ""):
        return False
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                 "gap": question[:200]},
                                ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False


def load_gaps(path: Path | str = "runs/gaps.jsonl",
              limit: int = 20) -> list[str]:
    target = Path(path)
    if not target.exists():
        return []
    gaps: list[str] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            gaps.append(str(json.loads(line).get("gap") or ""))
        except json.JSONDecodeError:
            continue
    # 最近的优先，去重
    seen: set[str] = set()
    ordered: list[str] = []
    for gap in reversed(gaps):
        if gap and gap not in seen:
            seen.add(gap)
            ordered.append(gap)
    return ordered[:limit]


HISTORY_PATH = "runs/explore-history.jsonl"


def load_history(path: Path | str = HISTORY_PATH,
                 days: float = 7.0) -> set[str]:
    """最近研究过的主题（默认 7 天内不再研究同一主题）。"""
    target = Path(path)
    if not target.exists():
        return set()
    import time

    cutoff = time.time() - days * 86400
    topics: set[str] = set()
    for line in target.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        try:
            stamp = time.mktime(time.strptime(str(record.get("at") or ""),
                                              "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            stamp = 0
        if stamp >= cutoff and record.get("topic"):
            topics.add(str(record["topic"]))
    return topics


def save_history(topic: str, path: Path | str = HISTORY_PATH) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "topic": topic[:200]}, ensure_ascii=False) + "\n")
