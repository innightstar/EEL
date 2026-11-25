# EEL 复刻骨架（M0–M1）

EEL = Experience **Evaluation** Layer，但它的实质不是记忆层，是**资产进化层**。

三个动词：**创造**（变异出新资产）、**优化**（改好资产）、**淘汰**（把低价值资产移出热路径）。
其余全部是服务这三件事的基础设施。

> 资产是**可选路线**，不是必须执行的规格。任务有起点和终点，Agent 可以自由探索；
> 流元模型提供的是"一条确切可行的路线"，作用是加速与降本。
> 因此：消融 = 撤回一条高速路 = 让 Agent 回到它的自然状态，**不产生分布偏移**。

## 本骨架实现什么

M0（骨架）与 M1（可复现性）的**承重部分**。这三件最无聊的东西决定了后面一切结论是否可信：

| 模块 | 作用 | 为什么承重 |
|---|---|---|
| `eel/trace.py` | 完备 trace schema | 缺候选集 → 不可识别；缺 `entry_basis` → 误进不可观测；缺 `effect_handles` → 闭包算错 |
| `eel/closure.py` | 调用闭包 vs **效应闭包** | 消融要按效应闭包；按调用闭包会静默读旧状态，差分是错的且不报错 |
| `eel/ablation.py` | **空消融噪声地板** | 方差大于你能动作的最小改进时，后面所有 Δ 都是自娱自乐 |

其余：`model`（流元模型）、`graph`（图投影 + 两类边 + 引用完整性）、`runner`（走路线 / 探索 / deviation）、`evaluate`（客观为主 + 人工可缺省，权重重新归一）、`store`（git 事实源 + 按 commit 快照）、`tools`（玩具域）。

## 目录

```
eel/                 包本体
assets/nodes/*.json  资产（唯一事实源，git 管理）
examples/demo.py     端到端演示
tests/               unittest
runs/                trace 输出（gitignored）
```

## 运行

```bash
python examples/demo.py

python -m unittest discover -s tests -t . -v
```

无第三方依赖，仅需 Python 3.10+ 与 git（`test_store` 在无 git 时自动跳过）。

## 资产模型

最小资产 = 一个点 + 入口条件 + 一条流。

```json
{
  "id": "flow.install",
  "kind": "flow",
  "entry": {},
  "action": {"tool": "install", "args": {}},
  "reads": ["cause", "cause_known"],
  "writes": ["build"],
  "children": [],
  "safe_to_explore": true,
  "durability": "invariant"
}
```

- `kind`: `route` / `flow` / `script` / `workflow` / `knowledge`
- `reads` / `writes` = **外部状态句柄**，效应闭包由它派生（R1 的补丁）
- `entry` = 入口条件。**这是一等字段**：误进比漏进危险，且消融看不见
- `durability`: `invariant`（环境不变量）/ `model_patch`（随模型版本过期）

## demo 输出的七个结论

1. 资产集与引用完整性门禁通过
2. `flow.tests` 在 `flow.install` 的**效应闭包**里，却不在**调用闭包**里 → R1 实证
3. 干净命中 vs 误进：`deviation` 是误进的唯一可见痕迹
4. **噪声地板**：路线全覆盖时为 0；一旦发生探索就出现
5. 配对消融：承重资产 `keep`、边缘资产落在噪声内、过松路线 `cold`
6. 零归因淘汰：`usage=0` 直接判死（不需要贡献估计）
7. trace 校验：字段完整性、倾向分归一、gap / deviation / explore 步统计

## 裁决是字典序，不是加权

```
质量是否下降？  是 → keep（承重）
                否 ↓
删掉是否更快？  是 → cold（无用，进冷路径）
                否 → keep（有效省步）
```

加权求和允许"用质量换成本"，而资产的存在理由恰恰是"同质更省"——一旦允许交换，
系统会稳定收敛到抄近路、跳过验证、少做检查。

## 尚未实现（M2+）

- 跨任务聚合与 held-out 置换准入（SPRT）
- 冷路径 + 回温配额 + 漂移探测
- 权重网络 × 贡献网络（含单调约束、固定参照篮归一）
- 泛用层：特性聚合、命中遥测、过期/矛盾检测、晋级通道
- 变异器（LLM 自由发挥 → 候选资产）与退化训练回路
- 点识别 / 进路判定的反例集维护

## 三条不能违反的顺序

1. **先测噪声地板**，再谈任何贡献值。
2. **消融/置换跑必须关检索噪声**（探索随机化只在采数据时开）。
3. **淘汰的零归因版本先上**：它不需要贡献估计，M0 一完成就能跑。
