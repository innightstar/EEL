# 外部 skill / agent：声明覆盖度矩阵

> 生成方式：`python scripts/score_skills.py`。
> **本报告不含任何对外部 skill 的执行结果。**

## 先读这三条，否则会误读下面的数

1. **这不是排行榜。** `N/A` 表示「该卡不声明适用此域」，不是 0 分。把 N/A 当 0 分，会得出「Voyager 很差」这种荒谬结论——它只是不在这个域。
2. **证据等级决定结论强度。** 目录名只能谈「存在性与命名意图」，文档只能谈「声明」，只有执行结果才能谈「能力」。
3. 证据等级混合 → executed: 可谈能力；docs: 只能谈声明；listing: 只能谈存在性与命名意图。**本报告不含任何执行结果。**

## 证据分级

| 等级 | 来源 | 能支撑的结论 | 本批数量 |
|---|---|---|---|
| executed（执行） | 我们真实跑过 | 能力 | 1 |
| docs（文档） | 仓库公开描述（api.github.com description） | 声明 | 3 |
| listing（目录名） | 仓库目录名 | 存在性与命名意图 | 6 |

## 矩阵

```
Voyager                  2/2 [docs] 覆盖=['embodied.skill', 'embodied.skill+verify'] 缺=[]
eel:dep-repair           2/2 [executed] 覆盖=['code.repair.build', 'code.repair.build+tests'] 缺=[]
pdf                      1/1 [listing] 覆盖=['doc.pdf.produce'] 缺=[]
pptx                     1/1 [listing] 覆盖=['doc.deck.produce'] 缺=[]
xlsx                     1/1 [listing] 覆盖=['doc.sheet.produce'] 缺=[]
docx                     1/2 [listing] 覆盖=['doc.word.produce'] 缺=['doc.word.produce+style']
webapp-testing           1/2 [listing] 覆盖=['web.test.report'] 缺=['web.test.report+shot']
AWM                      0/2 [docs] 覆盖=[] 缺=['web.test.report', 'web.test.report+shot']
superpowers              0/2 [docs] 覆盖=[] 缺=['code.repair.build', 'code.repair.build+tests']
algorithmic-art          N/A（该卡不声明适用此域）
```

## 逐卡明细

| skill | 适用域 | 覆盖 | 缺 | 证据 | 来源 |
|---|---|---|---|---|---|
| Voyager | embodied | 2/2 | — | docs | [https://github.com/MineDojo/Voyager](https://github.com/MineDojo/Voyager) |
| eel:dep-repair | code.repair | 2/2 | — | executed | [本仓库 eel-replica（assets/nodes/route.repair-missing-dep）](本仓库 eel-replica（assets/nodes/route.repair-missing-dep）) |
| pdf | doc.pdf | 1/1 | — | listing | [https://github.com/anthropics/skills/tree/main/skills/pdf](https://github.com/anthropics/skills/tree/main/skills/pdf) |
| pptx | doc.deck | 1/1 | — | listing | [https://github.com/anthropics/skills/tree/main/skills/pptx](https://github.com/anthropics/skills/tree/main/skills/pptx) |
| xlsx | doc.sheet | 1/1 | — | listing | [https://github.com/anthropics/skills/tree/main/skills/xlsx](https://github.com/anthropics/skills/tree/main/skills/xlsx) |
| docx | doc.word | 1/2 | doc.word.produce+style | listing | [https://github.com/anthropics/skills/tree/main/skills/docx](https://github.com/anthropics/skills/tree/main/skills/docx) |
| webapp-testing | web.test | 1/2 | web.test.report+shot | listing | [https://github.com/anthropics/skills/tree/main/skills/webapp-testing](https://github.com/anthropics/skills/tree/main/skills/webapp-testing) |
| AWM | web.test | 0/2 | web.test.report, web.test.report+shot | docs | [https://github.com/zorazrw/agent-workflow-memory](https://github.com/zorazrw/agent-workflow-memory) |
| superpowers | code.repair | 0/2 | code.repair.build, code.repair.build+tests | docs | [https://github.com/obra/superpowers](https://github.com/obra/superpowers) |
| algorithmic-art | art.generative | N/A | — | listing | [https://github.com/anthropics/skills/tree/main/skills/algorithmic-art](https://github.com/anthropics/skills/tree/main/skills/algorithmic-art) |

## 我们的 agent 作为参照

`eel:dep-repair` 是唯一一张 `executed` 卡：它在 `code.repair` 域上覆盖 `build_ok` 与 `tests_pass`，且经 `evalkit` 真实执行后评分（见 demo 第 16 节）。
放进这张表**不是为排名**，而是给出「同一把尺、不同证据等级」的样子。

## 已知缺口

- **没有执行**：外部 skill 的真实行为未验证，因此不能比较「做得好不好」。
- **正文未读**：`anthropics/skills` 的 SKILL.md 在本环境不可达（GitHub 正文页被阻断），`produces` 只能从目录名保守推断；`webapp-testing` 的截图能力因此没记。
- **任务集是我们定义的**：它反映「我们关心什么产物」，不代表这些 skill 的真实使用场景。

## 要提高证据等级，下一步需要

1. 在本机能跑的环境里用 `evalkit.CommandSubject` 接真实 CLI，证据升到 `executed`；
2. 逐份读 SKILL.md，把 `produces` 从目录名推断改成文档依据（升到 `docs`）；
3. 补一个「同域多实现」的对照（例如两个 docx skill），矩阵才有区分力。
