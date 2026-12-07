# @innightstar's EEL

**资产进化层**（Experience Evolution Layer）——让任务经验可跨会话复用的最小实现。

> 架构总览（一页纸）：[ARCHITECTURE.md](ARCHITECTURE.md)
> **行为契约（供内部实现逐条比对）**：[CONFORMANCE.md](CONFORMANCE.md)
> 发布与运维：[PUBLISH.md](PUBLISH.md) · 许可证：[MIT](LICENSE)

## 这个仓库的三个用途

**1. 从零复刻，与内部项目互相印证。**
把"行为"写成可机械比对的条目，而不是靠读代码觉得差不多。见
[CONFORMANCE.md](CONFORMANCE.md)：22 条契约，每条对应一个踩过的坑和一处可跑的
回归点。内部 EEL 可以直接拿它当差分测试清单。

**2. 在外部执行长任务。**
每轮落一次 git 提交、轮次日志只追加、中断可续跑、可回退到任意历史点：

```bash
python scripts/run_long_task.py --rounds 200            # 新任务
python scripts/run_long_task.py --rounds 200 --resume   # 断了接着跑
python scripts/run_stage1.py --resume                   # 批量跑任务清单
```

事实源是磁盘（`runs/long-state` git 仓 + `reports/long-task.jsonl`），不是内存。
所以进程被强杀也只损失当前这一轮。实测：跑到第 2 轮中断，续跑从第 3 轮开始，
一轮没重跑。

**3. 以 skill 形式接入 DSH。**
EEL 的能力不只在 Python 里——它被抽成三个技能，agent 直接说人话就能调用：

| 技能 | 管什么 |
|---|---|
| `eel` | 总入口：路由（新任务走 task，批量走 batch）+ 状态 |
| `eel-task` | 四层角色做一个新任务：拆解 → subagent 执行 → 校验 → 合并 |
| `eel-batch` | 批量跑已定义任务、看进度、出报告、查失败原因 |

安装一行：`python scripts/install_skills.py`（建 junction，DSH 自动发现，无需重启）。
**协议是软的（skill 文字），强制是硬的（`python -m eel.crew_cli` 会拒绝违规）**：
主 Agent 不许冒充执行层、空子图拒不接收、校验者不能是执行者、缺块不许合并。
详见 [reports/dsh-skill-install.md](reports/dsh-skill-install.md)。


EEL 最早被读作 Experience **Evaluation** Layer，但它的实质不是记忆层，是**资产进化层**。

三个动词：**创造**（变异出新资产）、**优化**（改好资产）、**淘汰**（把低价值资产移出热路径）。
其余全部是服务这三件事的基础设施。

> 资产是**可选路线**，不是必须执行的规格。任务有起点和终点，Agent 可以自由探索；
> 流元模型提供的是"一条确切可行的路线"，作用是加速与降本。
> 因此：消融 = 撤回一条高速路 = 让 Agent 回到它的自然状态，**不产生分布偏移**。

## 本骨架实现什么

M0（骨架）与 M1（可复现性）的**承重部分**。这三件最无聊的东西决定了后面一切结论是否可信：

| 模块 | 作用 | 为什么承重 |
|---|---|---|
| `eel/trace.py` | 完备 trace schema | 缺候选集 → 不可识别；缺 `entry_basis` → 误进不可观测；缺 `effect_handles` → 闭包算错；缺 `postcondition_ok` → 假成功不可见 |
| `eel/closure.py` | 调用闭包 vs **效应闭包** | 消融要按效应闭包；按调用闭包会静默读旧状态，差分是错的且不报错 |
| `eel/verify.py` | **后置条件校验** | 工具报 ok ≠ 效应发生。没有 Q，这种失败和成功在 trace 里无法区分 |
| `eel/mutate.py` | **变异器** | drop / reorder / merge 三种；只产候选，配对评估，从不自动上线 |
| `eel/phase.py` | **优化循环** | explore → converge → bottleneck 状态机；按"Q 失败率"区分能力瓶颈与搜索瓶颈 |
| `eel/optimize.py` | **主动优化** | 从 trace 定位浪费（未满足入口 / 零效应 / 面积大户），产出定点提案；只提不改 |
| `eel/paths.py` | **路径记忆** | trace → 路径候选；按 Wilson 下界排序、证据不足不选、并列取最省 |
| `assertlang/` | **断言基底** | 资产 Q 与评价断言共用语法；14 个操作符 + `all`/`any`/`not` + 静态校验（拼错 handle 立即报错） |
| `eel/reuse.py` | **复用账本（单批）** | 复用只能被测出来；"验证过的类 − 出生类"才是跨类证据 |
| `eel/distill.py` | **蒸馏到泛用知识** | 内部资产不泛化；跨任务复用走软的那条路，但必须是导出而非改写 |
| `eel/conflicts.py` | 知识层失效检测 | 过期可自动判定；竞争性预测只能进人工队列 |
| `eel/ledger.py` | **跨运行账本** | 按 (asset, version, task_class, model) 四元组分键，否则证据互相污染 |
| `eel/admission.py` | **准入闸门** | 配对 + SPRT；预算耗尽仍无定论 → 拒绝（错误接受的代价远大于拒绝） |
| `eel/lifecycle.py` | **冷路径状态机** | 冷路径不能是单向门：只要有冷资产，回温配额至少 1 |
| `eel/ablation.py` | **空消融噪声地板** | 方差大于你能动作的最小改进时，后面所有 Δ 都是自娱自乐 |
| `eel/manifest.py` | **AgentSet manifest** | 锁定资产快照 + 类边界 + schema ABI；存内容不存引用，否则工厂一改产物就变 |
| `eel/serve.py` | **推理期运行时** | 只留 P/Q 校验 + 计数；import 里没有 trace/ablation/ledger（有 AST 测试钉住） |
| `eel/task.py` | **任务契约** | 任务就是一个资产 `{P} task {Q}`：intent 不可变、acceptance 可判定、budget 判不收敛 |
| `eel/artifact.py` | **产出物层** | 默认本地 · 被引用即升级 · 失败/放弃强制归档；验收 = 断言 + 证据 + 未被替换 |
| `eel/cost.py` | **上下文面积** | 成本 = Σ 每步上下文长度；`notes`/`why` 不计入（否则会鼓励把文档优化掉） |
| `eel/specialize.py` | **特化就绪度** | 探索占比是**硬门槛**：路线之外还在兜底就不能冻结；只编译 READY |
| `eel/adversary.py` | **对抗校验** | 从反例差出区分特征 → `invalid_when` 候选 + held-out；**只建议，不自动写** |
| `eel/strategy.py` | 变异配比 | 创新/优化/修复配额；整数分配下创新**永不归零** |
| `eel/deploy_check.py` | 冻结后回归 | context shift（比状态+认领者+步数）· 零步假成功 · 多阶段认领互斥 |
| `eel/reopen.py` | **回流通道** | 归档按任务类聚合 → 补路线 / 补 Q / 收边界 / 只蒸馏；建议而非动作 |
| `eel/evalkit/` | **通用评价层** | 不 import 任何 eel 模块（AST 测试）；subject / tasks / plugins / suite / audit 五层 |
| `eel/eval_adapters.py` | 评价适配器 | 把 AgentSet 包成 Subject——**适配器在工厂侧**，评价侧不知道我们的存在 |

**模块分组与依赖方向**（`factory → kernel ← agentset`，工厂与产物零依赖）：

| 组 | 模块 |
|---|---|
| kernel | `model` `verify` `tools` |
| factory | `trace` `ablation` `runner` `reuse` `ledger` `admission` `distill` `conflicts` `lifecycle` `graph` `closure` `store` `evaluate` |
| agentset | `manifest` `serve` |

包 `eel/__init__.py` 不做 eager import——否则推理期会被迫加载整个工厂。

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

最小资产 = 一个点 + 入口条件 + 一条流 + 后置条件，即一个 `{P} flow {Q}` 三元组。

```json
{
  "id": "flow.install",
  "kind": "flow",
  "entry": {},
  "why": {
    "claim": "当病因确认为缺依赖时，装依赖是唯一能把 build 推进到 fixed 的动作",
    "evidence": ["episode:task-a"],
    "hypothesis": "cause"
  },
  "action": {"tool": "install", "args": {}},
  "expects": {"build": "fixed"},
  "reads": ["cause"],
  "writes": ["build"],
  "children": [],
  "safe_to_explore": true,
  "durability": "invariant"
}
```

- `kind`: `route` / `flow` / `script` / `workflow` / `knowledge`
- **`entry`（P）** = 入口条件，**一等字段**：误进比漏进危险，且消融看不见
- **`why`** = 可被推翻的假设 + 证据。没有它，变异没有靶子；`evidence` 同时决定这条资产能活多久
- **`expects`（Q）** = 后置条件，运行时可校验。**没有它，"工具报成功但什么都没变"在 trace 里和成功一模一样**
- `reads` / `writes` = **外部状态句柄**，效应闭包由它派生（R1 的补丁）
- `durability`: `invariant`（环境不变量）/ `model_patch`（随模型版本过期）

**不写进资产的两件事：**

| 问题 | 答案在哪 |
|---|---|
| 结构上使能了什么 | 可计算（`AssetSet.enables()`） |
| 价值上省了几步 | **测量层**，按 `(asset_id, version, model_version, asset_set_commit)` 存 |

写进资产等于把当前模型的数值冻结成长期资产的一部分——模型一升级就过期，且过期是静默的。

## demo 输出的结论

1. 资产集与引用完整性门禁通过；advisories 指出缺失的 `why` / `expects`
2. `flow.tests` 在 `flow.install` 的**效应闭包**里，却不在**调用闭包**里 → R1 实证
3. **后置条件抓住"假成功"**：工具返回 ok 但 `build` 仍是 `broken` → `postcondition unmet` + expected/actual
4. 干净命中 vs 误进：`deviation` 是误进的唯一可见痕迹
5. **噪声地板**：路线全覆盖时为 0；一旦发生探索就出现
6. 配对消融：承重资产 `keep`、边缘资产落在噪声内、过松路线 `cold`
7. 零归因淘汰：`usage=0` 直接判死（不需要贡献估计）
8. **复用账本**：`flow.rebuild` / `flow.tests` 因被重新组合进 cache-repair 路线而获得跨类证据；`flow.install` 停在 single-context
9. **蒸馏**：跨类已验证 + 有反例的资产被导出为 `assets/knowledge/*.json`（`action=null`，`expects` 降级为可校验预测），按 `derived_from` 去重
10. **M2**：跨运行账本（8 单元 / 24 次验证）· 准入闸门（更慢的候选 reject、更快的 accept）· 冷路径状态机（hot 1 / cold 2 / retired 1 → 回温后 hot 2 / retired 2）
11. **AgentSet**：2 个专职 Agent 各自锁定 4 个资产；推理期 task-a/b 完成 3 步、task-c 拒绝；**训练模式 27 条 trace vs 推理模式 0 条**；加一个过松 Agent 后多重认领率 0.00 → 0.33（边界重叠被实测抓到）
12. **任务契约与产出物**：`done` 需要断言 + 证据齐备；需求超出路线能力时记 `abandoned`（放弃率 0.50），不伪装成完成；归档 = 默认本地 + 引用升级 + **失败/放弃强制**（`stats: total=2 archive=2 forced=1`）
13. **委派**：同一任务（携带 2104 token 日志）直做面积 6475、步数 3；委派后面积 2342、步数 3 —— **面积 -64%，步数不变**。切片规格就是资产的 `reads`，不需要新 schema
14. **特化就绪度**：`route.repair-cache` / `route.repair-missing-dep` READY（探索 0%、实例 3）；`fix-generic` / `heavy-repair` / `legacy` 全部 blocked（从未命中）。只编译 READY 的两条
15. **对抗校验**：`route.fix-generic` 在 `task-c` 上误进 → 差出 `cause == dep_conflict` → 打补丁后同任务 `route=None`（回落到探索）、不再偏离；反例同时变成 held-out
16. **回流**：归档按任务类聚合 → `dep-repair → 补新路线（收不住）[abandoned×1 done×1] 证据 2 份`
17. **通用评价层**：我们的 Agent（outcome 1.00）与一个"别人家的 skill"（0.75）用**同一个 run_suite、同一套断言**直接比；金丝雀审计 PASS（full 1.00 / liar 0.00）；换成"采信自称成功"的评价器 → **FAIL**（分不开，报排序错误）
18. trace 校验：字段完整性、倾向分归一、gap / deviation / explore 步统计

## 复用：解耦是被测出来的，不是被声明的

目标：一次任务产生的资产能与本次任务**解耦**，在别的任务上复用。

但"可复用"不能写进资产，只能从证据里读。[eel/reuse.py](eel/reuse.py) 就是这本账：

| 字段 | 含义 |
|---|---|
| `origin` | 资产从哪个**任务类**来 |
| `validated_on` | 后置条件在哪些任务类上**真的成立** |
| `transfer` | `validated_on - {origin}` = 跨类复用证据 |

三条由它推出的结论：

1. **只有后置条件成立的执行才算验证。** 工具报 ok 不算；没有 `expects` 的资产根本无法被验证。
2. **探索段的执行不算复用证据。** 探索不挂 `asset_id`，它只证明"模型这次做对了"，不证明"这条资产可复用"。所以复用证据只能靠**主动在新任务类上评估**来积累。
3. **复用次数不能进绩效函数。** 一旦它成为优化目标，变异器会学会把资产写得更模糊——模糊的匹配更多任务、被用得更多、看起来更有价值。这是 popularity bias 在资产层，而它正好会毁掉解耦。

**复用的两条路，选错会毁掉精度：**

| 路 | 做法 | 代价 |
|---|---|---|
| 泛化 | 把资产改得更笼统 | 精度下降，对哪儿都不太对 |
| **参数化 + 组合** | 同一条可移植的流，换绑进不同路线 | 需要绑定机制 |

本骨架走第二条：`route.repair-cache` 没有新造 `rebuild` / `tests`，而是把 dep-repair 类里那两条流重新组合进一条新路线——这就是它们获得跨类证据的方式。

**状态句柄耦合**用绑定检查直接暴露：`binding_report(assets, target_env)` 列出在目标环境里绑不上的资产（缺哪个句柄）。路线级 Q 的句柄由子树产出，不算需求。

## 蒸馏：内部资产 → 泛用知识

内部资产**不追求泛化**——它天生就是对某一类任务的优化，泛化会拿精度换射程。跨任务的复用走另一条路：**定期把资产解析、蒸馏进泛用知识库**，以更软的方式复用经验。

[eel/distill.py](eel/distill.py) 的三条铁律：

1. **导出，不是改写。** 知识记录由结构化字段派生（`entry` → 适用条件，`expects` → 可校验预测，`origin` → provenance），`claim` 由字段拼出，不引入新信息。**自由总结那一步就是失真的入口**：资产是验证过的，话不是。
2. **带上反例。** 最值钱的出口不是"这条路有效"，而是"这几类必须区分"——反例来自 trace 里的 `deviation`。
3. **继承耐久性。** 源资产是 `model_patch`，知识就带短 TTL；否则怪癖会通过知识库永久存活（知识层没有消融机制，只能靠 TTL + 矛盾检测）。

**一套 schema，两个层次，义务不同：**

| 字段 | 内部资产 | 知识记录 |
|---|---|---|
| `entry`（P） | 何时走这条路线 | 适用条件 |
| `action` | 要执行的动作 | **null** |
| `expects`（Q） | 后置条件，**强制**校验 | **可校验的预测**，事后核对 |
| `durability` | 环境不变量 / 模型补丁 | 继承，作为 TTL 类 |

去重键是 `origin.derived_from = asset_id@version`；源资产改版才重新蒸馏。

**顺带的好处：淘汰有了软着陆。** 资产进冷路径时洞察已在知识库里，于是"杀掉资产"的代价从**丢经验**变成**降级到知识层**——这会让你更敢淘汰，而淘汰是三个动词里最便宜的那个。

## 裁决是字典序，不是加权

```
质量是否下降？        是 → keep（承重）
                      否 ↓
删掉是否更省上下文？  是 → cold（无用，进冷路径）
                      否 → keep（有效省面积）
```

**成本口径是上下文面积，不是步数**（`eel/cost.py`）：

```
面积 = Σ 每一步的上下文长度
```

因为 `3 步 × 8k` 比 `5 步 × 2k` 更贵，但按步数看前者更优——步数会把"把全部背景
一次注入"这种假优化记成收益。步数只在面积无信号时作为兜底代理。

估算本身有误差（没有分词器），所以面积差必须超过 **5% 的材料显著度**才算数；
`notes` / `why` 这类给人看的元数据**不计入**，否则会形成"写得越清楚越昂贵"的反向激励。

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
