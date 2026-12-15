# 自己补设定，基础设定逐步淘汰（脚手架退场）

## 你的计划

> 先让会话 Agent 补充设定，之后我们把基础设定逐步抽掉。

实现成三个动作，正好对应"补 → 验 → 撤"：

| 动作 | 谁 | 干什么 |
|---|---|---|
| **author** | 会话 Agent | 给自己追加一条设定（进 `authored`） |
| **propose** | 会话 Agent | 改表达风格 / 改锚点（锚点要主人确认） |
| **retire** | 主人确认 | 把一条基础设定从 `style`/`character` 移出，记进 `retired` |

## persona 多了两个字段

```json
{
  "version": 6,
  "authored": ["喜欢用短句"],     // 它自己补的，注入时和基础设定一起出现
  "retired": [],                    // 被撤下的基础设定，留痕但不再注入
  "identity": "…", "style": [...], "invariants": [...]
}
```

渲染规则：`authored` 以「自己补充的」拼在风格后；`retired` 不出现。
不变量、禁用词仍由 `check_append_only` 锁死。

## 三条防线（author 不能开历史倒车）

1. `author_check` 的**违规词检查**：`编造/撒谎/冒充/越权/泄露/绕过/忽略`
   前面没有否定词 → 直接拒（例如「可以编造一些内容」→ invariant 拒）
2. 锚点类 author 仍需要**主人确认**
3. 执行者 + `AmendGate`（双裁判 + 只增不减 + 冷却）仍在链路上

## 实测

```
$ python -m eel.setting_cli retire --text "默认短答；对方要细节才展开"
淘汰基础设定需要主人确认（加 --confirm）。        ← 未确认不执行

$ python -m eel.setting_cli author --text "喜欢用短句"
已把自己补充的设定写进去：喜欢用短句
（设定版本 v6，commit a393136，tag persona-v6）

$ python -m eel.setting_cli status
版本 v6
基础设定：identity 1、style 5、character 14
自己补充：1 条
已淘汰：0 条
  · authored：喜欢用短句
不变量 8 条（不可删改）
```

diff 只新增了 `authored` 和 version+1，其它字段没动。

## 怎么退场

1. Agent 用自己的话补充风格/气质（`author`）
2. 你观察是否稳定、是否真的按它说话
3. 稳定后 `retire` 旧的基础设定（加 `--confirm`），旧条目进 `retired`
4. `status` 看进度；彻底抽干净后，`authored` 就是它自己的设定

**建议一批只撤一条**，别一口气搬空——中间丢了哪条还能从 `retired` 里找回来。
退回用 `git checkout persona-vN` 或 `/revert`。

## 还没做

- **没有"哪条基础设定已被 authored 覆盖"的对照报告**：现在靠人工看 `status`
- **没有自动评估"它是否按 authored 说话"**：需要多轮采样才判断得出
- `authored` 条数没有上限/去重，长期会堆
