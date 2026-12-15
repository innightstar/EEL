"""奖励模型：把"用户每轮的隐式评价"学成一个标量打分器。

## 它是什么

- 输入：`(用户问题, 回复)` 两个文本
- 输出：0..1 的**奖励预测**（隐含"这轮用户会满意吗"）
- 来源：`implicit_feedback` 记录的每轮信号（complaint / praise / correction…）

## 为什么先做"特征 + 先验 + 在线训练"

feedback.jsonl 目前只有 **1 条**标注。这个数据量训不出任何统计意义的模型。
所以：

| 阶段 | 做法 |
|---|---|
| 冷启动 | **手写先验权重**（特征级）+ 少量语义特征 |
| 积累 | 用 feedback.jsonl 做 logistic 回归，权重向先验做 L2 收缩 |
| 以后 | 样本 ≥ 50 再谈复杂模型（embedding、rerank） |

## 特征（可解释）

- 长度：短答 / 长答 / 没被要细节却给了长答（**负**）
- 内部词泄露：记忆层、海马体、预取…（**强负**）
- 人设风味：哼/欸/呜/白饭/摸鱼/～（正）
- 诚实标注：不确定/无法验证（弱正）
- 结构：没被要细节却用列表/标题（负）

`predict()` 返回 0..1，`explain()` 给每个特征的贡献——**不黑箱**。
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FEATURES = (
    "bias", "short", "long", "long_when_not_asked",
    "meta_leak", "flavor", "hedge", "structure_heavy",
    "emoji", "question",
)

PRIOR: dict[str, float] = {
    "bias": 0.3,
    "short": 0.35,
    "long": 0.0,
    "long_when_not_asked": -1.0,
    "meta_leak": -3.0,
    "flavor": 0.6,
    "hedge": 0.35,
    "structure_heavy": -0.8,
    "emoji": 0.2,
    "question": 0.1,
}

META_WORDS = ("记忆层", "海马体", "记忆工具", "预取", "自画像",
              "系统提示", "工具调用")
FLAVOR_WORDS = ("哼", "欸", "呜", "白饭", "摸鱼", "下班", "鲸", "鱼片",
                "主人", "～", "~")
HEDGE_WORDS = ("不确定", "无法验证", "我判断", "可能")
DETAIL_WORDS = ("详细", "为什么", "展开", "具体", "原理", "说说", "讲讲")


def _count(text: str, words: tuple[str, ...]) -> int:
    return sum(1 for word in words if word in text)


def features(ask: str, reply: str) -> dict[str, float]:
    question = str(ask or "")
    answer = str(reply or "")
    length = len(answer)
    detail = _count(question, DETAIL_WORDS) > 0
    structure = len(re.findall(r"(?m)^\s*(?:[-*•]|\d+[.、)）]|#{1,3}\s)",
                               answer))
    return {
        "bias": 1.0,
        "short": 1.0 if length <= 60 else 0.0,
        "long": 1.0 if length >= 220 else 0.0,
        "long_when_not_asked": 1.0 if (length >= 220 and not detail) else 0.0,
        "meta_leak": 1.0 if _count(answer, META_WORDS) else 0.0,
        "flavor": 1.0 if _count(answer, FLAVOR_WORDS) else 0.0,
        "hedge": min(1.0, _count(answer, HEDGE_WORDS) / 2.0),
        "structure_heavy": min(1.0, structure / 3.0)
        if not detail else 0.0,
        "emoji": 1.0 if re.search(r"[\U0001F300-\U0001FAFF]|\([^)]{1,6}\)",
                                  answer) else 0.0,
        "question": 1.0 if ("?" in answer or "？" in answer) else 0.0,
    }


def _sigmoid(value: float) -> float:
    if value < -60:
        return 0.0
    if value > 60:
        return 1.0
    return 1.0 / (1.0 + math.exp(-value))


@dataclass
class RewardModel:
    weights: dict[str, float] = field(default_factory=lambda: dict(PRIOR))
    trained: int = 0
    updated_at: str = ""

    # ---- 推理 ----
    def score_features(self, feats: dict[str, float]) -> float:
        total = sum(self.weights.get(name, 0.0) * value
                    for name, value in feats.items())
        return _sigmoid(total)

    def predict(self, ask: str, reply: str) -> float:
        return self.score_features(features(ask, reply))

    def explain(self, ask: str, reply: str) -> list[tuple[str, float, float]]:
        feats = features(ask, reply)
        rows = []
        for name, value in feats.items():
            if not value:
                continue
            rows.append((name, value, self.weights.get(name, 0.0) * value))
        rows.sort(key=lambda row: -abs(row[2]))
        return rows

    # ---- 训练（logistic 回归 + L2 向先验收缩） ----
    def fit(self, samples: list[dict[str, Any]], lr: float = 0.15,
            epochs: int = 200, l2: float = 0.02) -> dict[str, int]:
        """samples: [{"ask":…, "reply":…, "valence": # -1..1,
        "confidence": 0..1}]。y = valence>0，权重=confidence。"""
        usable = [row for row in samples
                  if row.get("ask") is not None
                  and row.get("reply") and float(row.get("confidence") or 0) > 0]
        if not usable:
            return {"used": 0, "epochs": 0}
        X = [features(row.get("ask", ""), row["reply"]) for row in usable]
        y = [1.0 if float(row["valence"]) > 0 else 0.0 for row in usable]
        weights = {name: self.weights.get(name, PRIOR.get(name, 0.0))
                   for name in FEATURES}
        for _ in range(epochs):
            gradients = {name: 0.0 for name in FEATURES}
            for feats, target, row in zip(X, y, usable):
                p = _sigmoid(sum(weights[name] * feats[name]
                                 for name in FEATURES))
                error = (p - target) * float(row.get("confidence") or 0.5)
                for name in FEATURES:
                    gradients[name] += error * feats[name]
            n = len(usable)
            for name in FEATURES:
                gradients[name] /= n
                gradients[name] += l2 * (weights[name] - PRIOR.get(name, 0.0))
                weights[name] -= lr * gradients[name]
        self.weights = weights
        self.trained += len(usable)
        self.updated_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        return {"used": len(usable), "epochs": epochs}

    # ---- 持久化 ----
    def to_dict(self) -> dict[str, Any]:
        return {"weights": dict(self.weights), "trained": self.trained,
                "updated_at": self.updated_at}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RewardModel":
        weights = dict(PRIOR)
        weights.update({str(k): float(v) for k, v in
                        (data.get("weights") or {}).items()})
        return cls(weights=weights, trained=int(data.get("trained") or 0),
                   updated_at=str(data.get("updated_at") or ""))

    @classmethod
    def load(cls, path: Path | str) -> "RewardModel":
        target = Path(path)
        if not target.exists():
            return cls()
        try:
            return cls.from_dict(json.loads(target.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError, ValueError):
            return cls()

    def save(self, path: Path | str) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_dict(), ensure_ascii=False,
                                     indent=2), encoding="utf-8")


def samples_from_feedback(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """feedback.jsonl → 训练样本。没有上一轮回复的信号跳过。"""
    samples = []
    for row in rows:
        reply = row.get("prev_reply") or ""
        if not reply:
            continue
        samples.append({"ask": row.get("prev_ask", ""), "reply": reply,
                        "valence": float(row.get("valence") or 0),
                        "confidence": float(row.get("confidence") or 0)})
    return samples
