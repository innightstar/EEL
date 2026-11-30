# @innightstar's EEL — 发布清单

**状态：已推送。** 仓库 `git@github.com:innightstar/EEL.git`，分支 `main`。

## 一、已定的事项

| 项 | 决定 |
|---|---|
| 项目名 | **@innightstar's EEL** |
| 仓库 | `innightstar/EEL`（GitHub 上建的就是大写 `EEL`） |
| 账号 | `innightstar` |
| 可见性 | **private**（等你看过 `ARCHITECTURE.md` 再决定要不要公开） |
| 许可证 | **MIT**（`LICENSE` 已加，Copyright 2026 innightstar） |
| 抓取语料 | **保留**（`data/skillhub/*.jsonl` 4.6 MB 随仓库走） |
| 分支 | `main` |
| 认证 | **deploy key**（`~/.ssh/eel_deploy`，仅本仓库、带写权限） |

### 一个踩过的坑：Windows 路径的转义

`git config core.sshCommand "ssh -i C:\Users\...\eel_deploy"` **会坏**——
git config 把反斜杠当转义符，存进去变成 `C:Users26512`，然后报
`Identity file ... not accessible`。

正确写法是正斜杠：

```bash
git config core.sshCommand "ssh -i C:/Users/<你>/.ssh/eel_deploy -o IdentitiesOnly=yes"
```

## 二、体检结果（都已实测）

- [x] 本目录是独立仓库（`git rev-parse --show-toplevel` 指向自身，不是父 workspace 的子目录）
- [x] 工作区干净，`size-pack` 仅 205 KiB
- [x] `.gitignore` 覆盖 `__pycache__/`、`*.py[cod]`、`.venv/`、`runs/`、`logs/`
- [x] **密钥扫描：无泄漏**（186 个文件，只命中 `.credentials.yaml` 这个路径字符串）
- [x] 私钥不在仓库里（在 `~/.ssh/eel_deploy`）
- [x] 环境路径已脱敏（`reports/dsh-interface.md` 里的绝对路径改为 `<安装目录>` / `~/.dsh`）
- [x] 测试全绿：497 个，约 7 秒
- [x] 远端 `main` 与本地 HEAD 一致（`1dae6df`）

## 三、日常推送

```bash
cd eel-replica
git push
# 密钥已配在 core.sshCommand，只对本仓库生效，不影响其他仓库
```

改部署密钥 / 换机器时：

```bash
ssh -T git@github.com     # 应回：Hi innightstar/EEL! You've successfully authenticated...
```

## 四、安全说明（重要）

- **不要用账号密码推送**：GitHub 自 2021-08 起已停用密码认证，必须 PAT 或 SSH。
- 任何以明文形式发出去的密码/令牌都应视为已泄漏，**建议立即更换**。
- 本仓库**从未**包含 `~/.dsh/.credentials.yaml`，也不应该为了让 demo 跑通而加进来。

## 五、推送后建议补

| 项 | 理由 |
|---|---|
| GitHub Actions 跑测试 | 497 个测试 7 秒，做门禁几乎零成本 |
| `CITATION.cff` | 若要进论文 |
| 把仓库转 public | 至少先通读一遍 `ARCHITECTURE.md`，确认没有环境信息残留 |

## 四、安全说明（重要）

- **不要用账号密码推送**：GitHub 自 2021-08 起已停用密码认证，必须 PAT 或 SSH。
- 任何以明文形式发出去的密码/令牌都应视为已泄漏，**建议立即更换**。
- 本仓库**从未**包含 `~/.dsh/.credentials.yaml`，也不应该为了让 demo 跑通而加进来。

## 五、推送后建议补

| 项 | 理由 |
|---|---|
| GitHub Actions 跑测试 | 497 个测试 7 秒，做门禁几乎零成本 |
| `CITATION.cff` | 若要进论文 |
| 把仓库转 public | 至少先通读一遍 `ARCHITECTURE.md`，确认没有环境信息残留 |
