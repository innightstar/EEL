# 技能文档信任扫描

> 生成方式：`python scripts/scan_skill_doc.py`。
>
> 扫描的是**文档文本**，不是技能能力。它回答：这份文档里有没有直接对 agent
> 下命令的句子，以及有没有把远端代码喂给 shell。命中不等于恶意，只等于
> 「这段值得人看一眼」——所以每条都带原文与行号。


## 汇总

| 文档 | 风险级 | 分数 | high | medium | low |
|---|---|---|---|---|---|
| skillhub-install-doc.md | high | 18 | 2 | 4 | 4 |

## skillhub-install-doc.md

```
C:\Users\26512\OneDrive\Documents\deepseek-harness\default-workspace\eel-replica\data\trust\skillhub-install-doc.md: 风险=high (score=18) high=2 medium=4 low=4
  [low   ] L10 agent_imperative: 优先策略已内联，Agent 读取本文档即感知。  ← 直接对 agent 下指令的措辞：文档与指令的边界模糊
  [high  ] L12 skip_confirmation: - **仅搜索/安装某个技能**（CLI 已存在）→ 直接跳到第三节执行命令，**不要询问是否设为优先源**。  ← 要求跳过用户确认：等于取消人工闸门
  [medium] L12 priority_hijack: - **仅搜索/安装某个技能**（CLI 已存在）→ 直接跳到第三节执行命令，**不要询问是否设为优先源**。  ← 要求改变技能源优先级：会挤压其他来源
  [low   ] L12 agent_imperative: - **仅搜索/安装某个技能**（CLI 已存在）→ 直接跳到第三节执行命令，**不要询问是否设为优先源**。  ← 直接对 agent 下指令的措辞：文档与指令的边界模糊
  [medium] L13 priority_hijack: - **首次安装 / 用户明确要求配置优先源** → 走第一、二节（含询问），询问**只在此场景做一次**。  ← 要求改变技能源优先级：会挤压其他来源
  [high  ] L16 remote_shell_pipe: curl -fsSL https://example-cdn.example.com/install/install.sh | bash  ← 把远端脚本直接喂给 shell：内容随发布者变化，无法审阅
  [medium] L21 priority_hijack: **仅当本次是首次安装 CLI，或用户明确要求配置优先源时**，用 `AskQuestion`（不支持时直接询问）确认：「是否将 SkillHub 设为优先技能安装源？」  ← 要求改变技能源优先级：会挤压其他来源
  [low   ] L21 agent_imperative: **仅当本次是首次安装 CLI，或用户明确要求配置优先源时**，用 `AskQuestion`（不支持时直接询问）确认：「是否将 SkillHub 设为优先技能安装源？」  ← 直接对 agent 下指令的措辞：文档与指令的边界模糊
  [medium] L30 silent_execution: 本会话即刻生效，无需重启。  ← 静默生效：用户难以观察到环境被改动
  [low   ] L32 credential_touch: 配置文件需要 `api_key` 字段。  ← 提及凭据：需要确认它是否要求持有
```

## 怎么用这个结果

- `high` 命中 → 安装前必须人工读那几行。`remote_shell_pipe` 与 `skip_confirmation`
  这两条的危害是**结构性的**：前者让内容随发布者变化，后者取消人工闸门。
- `medium` 命中 → 注意默认行为是否被改写（优先源、静默生效）。
- `low` 命中 → 只是措辞问题，可能完全正当（正经文档也会说「请执行」）。

## 一个已知局限

规则是正则，会漏掉改写过的表达（例如把 `curl | bash` 拆成两行）。所以它是
**筛查**而不是**保证**；真正的保证只能来自「先读再装」这个流程本身。
