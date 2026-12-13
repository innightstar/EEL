"""稀疏神经矩阵实验：稀疏到底能不能保住回忆能力，同时少算。

## 问题

用户的方向：人脑的能效来自"只有一小部分网络在参与计算"。
那问题是：**把连接稀疏化之后，能力掉多少？**

## 做法（可复现的小实验，不训练大模型）

任务：**联想回忆**。给 N 个 key→value 对（模拟记忆条目），
输入带噪声的部分 key，要求输出完整 value。

三种网络，参数规模相近：

| 名称 | 结构 | 参与计算的比例 |
|---|---|---|
| dense | 全连接线性 + ReLU | 100% |
| topk | 每层只保留 k 个最大激活（k-WTA） | k/d |
| hashed | 固定稀疏随机投影（不训练） | 1/√d |

指标：**召回准确率** vs **活跃突触比例**（活跃 FLOPs 的代理）。
如果 top-k 在 10% 活跃突触下还能保住大部分准确率，就说明"稀疏不必然掉能力"。

## 这不是 LLM

只是把"稀疏 vs 稠密"这件事放在可测量的规模上。结论不能直接搬到 LLM 上，
但它能回答一个具体问题：**同样的参数预算，稀疏投入比例降到 10% 时
回忆容量还剩多少。**
"""

from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass
class Result:
    name: str
    accuracy: float
    active_ratio: float
    params: int

    def line(self) -> str:
        return (f"{self.name:<8} 准确 {self.accuracy * 100:5.1f}%  "
                f"活跃突触 {self.active_ratio * 100:5.1f}%  "
                f"参数 {self.params}")


def make_task(n_pairs: int, dim: int, noise: float,
              seed: int = 0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    # 随机单位 key：允许 N > dim（超完备），这时 pattern 之间开始互相干扰，
    # 才看得出"参与计算的连接变少"要付什么代价
    keys = rng.normal(size=(n_pairs, dim))
    keys /= np.linalg.norm(keys, axis=1, keepdims=True)
    values = rng.normal(size=(n_pairs, dim))
    values /= np.linalg.norm(values, axis=1, keepdims=True)
    # 噪声按维度归一：否则 64 维下噪声范数 = noise*sqrt(dim)，会盖过信号
    queries = keys + rng.normal(scale=noise / np.sqrt(dim), size=keys.shape)
    queries /= np.linalg.norm(queries, axis=1, keepdims=True)
    return keys, values, queries


def build_mapping(keys: np.ndarray, values: np.ndarray) -> np.ndarray:
    """最小二乘求 W：keys @ W ≈ values。"""
    return np.linalg.pinv(keys) @ values


def recall_accuracy(queries: np.ndarray, values: np.ndarray,
                    mapping: np.ndarray, topk: int = 0) -> tuple[float, float]:
    """topk>0 时每行只保留 k 个最大激活，返回 (准确率, 活跃比例)。"""
    output = queries @ mapping
    if topk > 0:
        dim = output.shape[1]
        k = max(1, min(topk, dim))
        threshold = np.partition(output, -k, axis=1)[:, -k][:, None]
        mask = output >= threshold
        output = output * mask
        active = float(mask.mean())
    else:
        active = 1.0
    # 最近邻判断：输出与哪个 value 最接近
    normalized = output / (np.linalg.norm(output, axis=1, keepdims=True) + 1e-9)
    scores = normalized @ values.T
    predicted = scores.argmax(axis=1)
    truth = np.arange(len(queries))
    return float((predicted == truth).mean()), active


def hashed_projection(keys: np.ndarray, values: np.ndarray, dim: int,
                      seed: int = 0) -> np.ndarray:
    """固定稀疏随机投影：每个输入只连到 1/√dim 的输出（不训练）。"""
    rng = np.random.default_rng(seed)
    fan = max(1, int(round(math.sqrt(dim))))
    mapping = np.zeros((dim, dim), dtype=np.float64)
    for row in range(dim):
        targets = rng.choice(dim, size=fan, replace=False)
        mapping[row, targets] = rng.normal(size=fan) / math.sqrt(fan)
    return mapping


def run(n_pairs: int = 40, dim: int = 64, noise: float = 0.55,
        seed: int = 0) -> list[Result]:
    keys, values, queries = make_task(n_pairs, dim, noise, seed)
    mapping = build_mapping(keys, values)

    results: list[Result] = []
    accuracy, active = recall_accuracy(queries, values, mapping)
    results.append(Result("dense", accuracy, active, dim * dim))

    for fraction in (0.5, 0.2, 0.1):
        k = max(1, int(dim * fraction))
        accuracy, active = recall_accuracy(queries, values, mapping, topk=k)
        results.append(Result(f"top{k}/{dim}", accuracy, active, dim * dim))

    sparse = hashed_projection(keys, values, dim, seed)
    accuracy, active = recall_accuracy(queries, values, sparse)
    fan = max(1, int(round(math.sqrt(dim))))
    results.append(Result("hashed", accuracy, fan / dim, dim * fan))
    return results


def capacity(structures: dict[str, int], dim: int, noise: float,
             max_pairs: int, seeds: int) -> dict[str, int]:
    """每个结构能记住多少对（准确率 ≥ 90% 的最大 N）。"""
    out: dict[str, int] = {}
    for name, topk in structures.items():
        best = 0
        misses = 0
        for n_pairs in range(4, max_pairs + 1, 4):
            scores = []
            for seed in range(seeds):
                keys, values, queries = make_task(n_pairs, dim, noise, seed)
                if name == "hashed":
                    mapping = hashed_projection(keys, values, dim, seed)
                else:
                    mapping = build_mapping(keys, values)
                accuracy, _ = recall_accuracy(queries, values, mapping,
                                              topk=topk)
                scores.append(accuracy)
            mean = sum(scores) / len(scores)
            if mean >= 0.95:
                best = n_pairs
                misses = 0
            else:
                misses += 1
                if misses >= 2:
                    break
        out[name] = best
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--dim", type=int, default=64)
    parser.add_argument("--noise", type=float, default=0.35)
    parser.add_argument("--max-pairs", type=int, default=40)
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--json", default="")
    args = parser.parse_args(argv)

    dim = args.dim
    structures = {"dense": 0, "top50%": max(1, dim // 2),
                  "top20%": max(1, dim // 5), "top10%": max(1, dim // 10),
                  "hashed": 0}
    caps = capacity(structures, dim, args.noise, args.max_pairs, args.seeds)

    print(f"联想回忆容量（维度 {dim}，噪声 {args.noise}，"
          f"{args.seeds} 个种子取平均，阈值 90%）\n")
    print(f"{'结构':<10}{'容量(对)':>10}{'相对稠密':>10}{'活跃突触':>10}")
    print("-" * 42)
    dense_cap = max(1, caps.get("dense", 1))
    rows = []
    for name in structures:
        if name == "hashed":
            active = 1 / math.sqrt(dim)
        elif name == "dense":
            active = 1.0
        else:
            active = structures[name] / dim
        cap = caps[name]
        print(f"{name:<10}{cap:>10}{cap / dense_cap * 100:>9.0f}%"
              f"{active * 100:>9.1f}%")
        rows.append({"name": name, "capacity": cap,
                     "relative": round(cap / dense_cap, 3),
                     "active_ratio": round(active, 4)})

    if args.json:
        Path(args.json).write_text(json.dumps(rows, ensure_ascii=False,
                                              indent=2), encoding="utf-8")
        print(f"\n已写 {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
