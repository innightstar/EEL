# 把 EEL 装成 DSH 技能

## 一、DSH 的技能发现规则（读自安装版文档）

来源：`node_modules/@deepseek-ai/dsh-agent-preset/skills/dsh-doc` +
asar 内 `dsh-skill-filesystem` 的包文档。

**形态**：技能是扫描根**第一层**的目录 bundle `<name>/SKILL.md`，或平铺文件
`<name>.md`。**嵌套的 `**/SKILL.md` 不会被发现**。

**frontmatter**：必填 `name`、`description`；可选 `whenToUse`、`metadata`、
`disable-model-invocation`、`user-invocable`。布尔字段拼错会**整条丢弃并告警**，
不会静默放行。

**扫描根与优先级**：

| Rank | 来源 | 路径 |
|---|---|---|
| 100 | `project-dsh` | `<projectRoot>/.dsh/skills` |
| 200 | `project-agents` | `<projectRoot>/.agents/skills` |
| 300 | `custom` | `Config.customSkillDirs` |
| 400 | `user-dsh` | `<dshHome>/skills` |
| 500 | `user-agents` | `<agentsHome>/skills` |
| 600 | bundled | `$DSH_BUNDLED_SKILL_DIR` |

`projectRoot` = **最近的含 `.git` 的祖先**；没有就用当前 cwd。

**会自动 watch**：新增/改名/删除技能会进下一次目录，**不用重启**。

## 二、本机的实际情况

```
workspace  C:\Users\26512\OneDrive\Documents\deepseek-harness\default-workspace
祖先 .git   无 → projectRoot = workspace 本身
仓库       <workspace>/eel-replica（自己有 .git）
```

所以选 **rank 100**：`<workspace>/.dsh/skills/eel`。

## 三、怎么装的

用 **junction** 指向仓库里的那份，保持单一事实源（改仓库即改技能）：

```powershell
$ws = "C:\Users\26512\OneDrive\Documents\deepseek-harness\default-workspace"
New-Item -ItemType Directory -Force -Path "$ws\.dsh\skills" | Out-Null
cmd /c mklink /J "$ws\.dsh\skills\eel" "$ws\eel-replica\skills\eel"
```

不用复制的原因：复制会产生两份真相，改一份另一份过期——而且过期是**静默的**。

## 四、验证（都实测过）

| 检查 | 结果 |
|---|---|
| 目录被扫描到 | 技能目录里出现 `eel` |
| **不用重启** | 建 junction 后同一会话内即出现 |
| frontmatter 合法 | `skill eel` 能加载（不合法会被整条丢弃） |
| body 与资源基 | 基目录 = `.dsh/skills/eel`（junction 路径） |
| 命令可跑 | 从 workspace 根执行 `python eel-replica/scripts/run_stage1.py --resume` 成功 |

实测输出：

```
续跑：跳过已完成的 6 个
完成 0 个，用时 0.0s
```

## 五、换机器要做什么

`.dsh/skills` 是**环境本地**的，不在 git 里。新机器上重做一次 junction（或复制目录）。
不想用 junction 的话，两条替代：

1. 把目录复制到 `~/.dsh/skills/eel`（rank 400，全局生效）；
2. 配 `@deepseek-ai/dsh-skill-filesystem` 的 `customSkillDirs`（rank 300）。

## 六、卸载 / 临时关掉

```powershell
# 卸掉（只删链接，不动仓库）
cmd /c rmdir "<workspace>\.dsh\skills\eel"
```

只对模型隐藏、保留给人用：在 frontmatter 加 `disable-model-invocation: true`。
只对人隐藏：`user-invocable: false`。

## 七、这个 skill 现在能做什么

把用户的一句话映射成 EEL 操作：

| 用户说 | 实际执行 |
|---|---|
| "把剩下的任务跑完" | `scripts/run_stage1.py --resume` |
| "只跑前 4 个" | `--limit 4` |
| "现在什么情况" | `python -m eel.cli status`（结构化） |
| "出个报告" | `python -m eel.cli report` |

**边界**：它不会自动扩任务族、不接 DSH 内部 API、不替你判断质量好坏
（质量靠冻结基准逐格对照）。这些都写在 SKILL.md 里。
