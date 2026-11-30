# @innightstar's EEL — 发布清单

推到 GitHub 的完整步骤。**状态：除最后一步 push 外，全部就绪。**

## 一、已定的事项

| 项 | 决定 |
|---|---|
| 项目名 | **@innightstar's EEL** |
| 仓库名 | `eel`（GitHub 仓库名不能含 `@` 和 `'`，所以用短名；全名写在 README 标题与仓库描述里） |
| 账号 | `innightstar` |
| 可见性 | **private**（等你看过 `ARCHITECTURE.md` 再决定要不要公开） |
| 许可证 | **MIT**（`LICENSE` 已加，Copyright 2026 innightstar） |
| 抓取语料 | **保留**（`data/skillhub/*.jsonl` 4.6 MB 随仓库走） |
| 分支 | `main` |

## 二、体检结果（都已实测）

- [x] 本目录是独立仓库（`git rev-parse --show-toplevel` 指向自身，不是父 workspace 的子目录）
- [x] 工作区干净，`size-pack` 仅 205 KiB
- [x] `.gitignore` 覆盖 `__pycache__/`、`*.py[cod]`、`.venv/`、`runs/`、`logs/`
- [x] **密钥扫描：无泄漏**（186 个文件，只命中 `.credentials.yaml` 这个路径字符串）
- [x] 环境路径已脱敏（`reports/dsh-interface.md` 里的绝对路径改为 `<安装目录>` / `~/.dsh`）
- [x] 测试全绿：497 个，约 7 秒

## 三、推送步骤（需要你执行）

### 1. 在 GitHub 建空仓库

- 名字 **`eel`**，可见性 **Private**
- **不要**勾选初始化 README / .gitignore / LICENSE（会与本地冲突）
- 描述可填：`@innightstar's EEL — 资产进化层：让任务经验可跨会话复用`

### 2. 加 deploy key（已替你生成）

本机已生成密钥对，`core.sshCommand` 已在本仓库配好，只对这一个仓库生效：

```
私钥  ~/.ssh/eel_deploy
公钥  ~/.ssh/eel_deploy.pub
```

公钥内容（整行复制）：

```
ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKBMFIoTann+4C8oD0C7d+WH8Ini1s+IRuNIQfjARtUf innightstar-eel-deploy
```

加到：**仓库 → Settings → Deploy keys → Add deploy key**

> ⚠️ **必须勾选 "Allow write access"**，否则只能拉不能推。
> 没勾的话 push 会报 `Permission denied (publickey)`。

### 3. 推送

```bash
cd eel-replica
ssh -T git@github.com     # 应回：Hi innightstar/eel! You've successfully authenticated...
git push -u origin main
```

### 备选：PAT（HTTPS）

不想用 deploy key 的话：

1. GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained**
2. 权限：只给 `innightstar/eel` 的 **Contents: Read and write**
3. ```bash
   cd eel-replica
   git remote set-url origin https://github.com/innightstar/eel.git
   git push -u origin main   # 用户名 innightstar，密码粘贴 PAT
   ```

### 备选：账号级 SSH key

已有 `~/.ssh/id_ed25519` 的话，把它加到 GitHub 的 **Settings → SSH and GPG keys**，
然后 `git config --unset core.sshCommand`，让全局密钥生效。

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
