import io
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "lab")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

import numpy as np
from sparse_assoc import build_mapping, make_task, recall_accuracy

for n in (4, 6, 10, 20):
    keys, values, queries = make_task(n, 64, 0.35, 0)
    mapping = build_mapping(keys, values)
    accuracy, _ = recall_accuracy(queries, values, mapping)
    # 直接看输出与真值的方向相似度
    out = queries @ mapping
    cos = (out * values).sum(axis=1) / (
        np.linalg.norm(out, axis=1) * np.linalg.norm(values, axis=1) + 1e-9)
    print(f"N={n:3d} acc={accuracy:.2f} 平均余弦={cos.mean():.3f} "
          f"最小={cos.min():.3f}")
