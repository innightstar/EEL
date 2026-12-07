# 把 EEL 装成 DSH 技能

## 一、三个技能，各管一段

| 技能 | 管什么 | 什么时候被选中 |
|---|---|---|
| **`eel`** | 总入口：路由 + 状态 | 需要判断"这次用哪个能力" |
| **`eel-task`** | 四层角色做一个新任务 | 用户给的是"要做一件事" |
| **`eel-batch`** | 批量跑已定义任务、看进度、出报告 | 用户说"跑完剩下的/进度/报告" |

拆开的理由：**协议不一样**。做新任务要求拆解 + 派 subagent + 校验；
批处理只是一条命令跑清单。混成一个 skill，agent 会按轻的那条路走——
上一次 323 步的主 Agent 全程自己干，就是没有协议约束的结果。

## 二、DSH 的技能发现规则（读自安装版文档）

来源：`node_modules/@deepseek-ai/dsh-agent-preset/skills/dsh-doc` +
asar 内 `dsh-skill-filesystem` 的包文档。

**形态**：扫描根**第一层**的目录 bundle `<name>/SKILL.md`，或平铺文件 `<name>.md`。
**嵌套的 `**/SKILL.md` 不会被发现。**

**frontmatter**：必填 `name`、`description`；可选 `whenToUse`、`metadata`、
`disable-model-invocation`、`user-invocable`。布尔字段拼错会**整条丢弃并告警**。

**扫描根与优先级**：

| Rank | 来源 | 路径 |
|---|---|---|
| 100 | `project-dsh` | `<projectRoot>/.dsh/skills` |
| 200 | `project-agents` | `<projectRoot>/.agents/skills` |
| 300 | `custom` | `Config.customSkillDirs` |
| 400 | `user-dsh` | `<dshHome>/skills` |
| 500 | `user-agents` | `<agentsHome>/skills` |
| 600 | bundled | `$DSH_BUNDLED_SKILL_DIR` |

`projectRoot` = **最近的含 `.git` 的祖先**；没有就用 cwd。
**会自动 watch**：新增/改名/删除会进下一次目录，**不用重启**。

## 三、本机的实际情况

```
workspace  C:\Users\26512\OneDrive\Documents\deepseek-harness\default-workspace
祖先 .git   无 → projectRoot = workspace 本身
仓库       <workspace>/eel-replica（自己有 .git）
```

选 **rank 100**：`<workspace>/.dsh/skills/`。

## 四、怎么装（一条命令）

```bash
python eel-replica/scripts/install_skills.py
```

它给 `eel-replica/skills/*` 每个目录建一个 **junction** 到
`<workspace>/.dsh/skills/<name>`，保持单一事实源（改仓库即改技能）。

```powershell
# 等价的手工做法
cmd /c mklink /J "$ws\.dsh\skills\eel" "$ws\eel-replica\skills\eel"
```

不用复制的原因：复制会产生两份真相，改一份另一份过期——而且过期是**静默的**。

装到用户级（rank 400，全局生效）：

```bash
python eel-replica/scripts/install_skills.py --target ~/.dsh/skills
```

只看会做什么：`--dry-run`。

## 五、验证（都实测过）

| 检查 | 结果 |
|---|---|
| 三个目录都被扫描到 | 技能目录同时出现 `eel` / `eel-task` / `eel-batch` ✅ |
| **不用重启** | 建 junction 后同一会话内即出现 ✅ |
| frontmatter 合法 | 三个都能加载（不合法会整条丢弃）✅ |
| 命令可跑 | 从 workspace 根 `python eel-replica/scripts/run_stage1.py --resume` ✅ |

## 六、协议是"软的"，强制是"硬的"

这点必须说清，否则会误以为装了 skill 就有约束：

| 层 | 形态 | 靠什么生效 |
|---|---|---|
| **skill** | 文字协议（先拆解、派 subagent、再校验） | 模型读它并遵守——**可以违反** |
| **`crew_cli`** | 命令校验 | **违反就报错**：主 Agent 不许冒充执行层、空子图拒收、校验者不能是执行者、缺块不许合并 |

所以真正的强制点在 `python -m eel.crew_cli`。skill 只负责让 agent **知道**该这么走。

## 七、换机器 / 卸载

```bash
# 换机器：重跑一次安装（junction 是环境本地的，不在 git 里）
python eel-replica/scripts/install_skills.py

# 卸载（只删链接，不动仓库）
cmd /c rmdir "<workspace>\.dsh\skills\eel-task"
```

只对模型隐藏、保留给人用：frontmatter 加 `disable-model-invocation: true`。
只对人隐藏：`user-invocable: false`。
