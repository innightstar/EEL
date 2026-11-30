# @innightstar's EEL — 发布清单

**状态：已推送并经恢复验证。** 仓库 `git@github.com:innightstar/EEL.git`，分支 `main`。

## 一、已定的事项

| 项 | 决定 |
|---|---|
| 项目名 | **@innightstar's EEL** |
| 仓库 | `innightstar/EEL`（GitHub 上建的就是大写 `EEL`） |
| 账号 | `innightstar` |
| 可见性 | **private** |
| 许可证 | **MIT**（`LICENSE`，Copyright 2026 innightstar） |
| 抓取语料 | **保留**（`data/skillhub/*.jsonl` 随仓库走） |
| 分支 | `main` |
| 认证 | **deploy key**（`~/.ssh/eel_deploy`，仅本仓库、带写权限） |

### 一个踩过的坑：Windows 路径的转义

`git config core.sshCommand "ssh -i C:\Users\...\eel_deploy"` **会坏**——
git config 把反斜杠当转义符，存进去变成 `C:Users26512`，然后报
`Identity file ... not accessible`。必须用正斜杠：

```bash
git config core.sshCommand "ssh -i C:/Users/<你>/.ssh/eel_deploy -o IdentitiesOnly=yes"
```

## 二、体检结果（都已实测）

- [x] 本目录是独立仓库（不是父 workspace 的子目录）
- [x] 工作区干净，`size-pack` 仅 205 KiB
- [x] `.gitignore` 覆盖 `__pycache__/`、`*.venv*/`、`runs/`、`logs/`
- [x] **密钥扫描：无泄漏**（只命中 `.credentials.yaml` 这个路径字符串）
- [x] 私钥不在仓库里（在 `~/.ssh/eel_deploy`）
- [x] 环境路径已脱敏（`reports/dsh-interface.md` 里的绝对路径改为 `<安装目录>` / `~/.dsh`）
- [x] 全仓 187 个文本文件**均为合法 UTF-8**
- [x] 测试全绿：497 个，约 6–7 秒
- [x] 远端 `main` 与本地 HEAD 一致

## 三、日常推送

```bash
cd eel-replica
git push
# 密钥已配在 core.sshCommand，只对本仓库生效，不影响其他仓库
```

## 四、备份与恢复（已实测）

**远端是完整备份，不是「看起来推上去了」。** 验证方式：全新克隆 + 在克隆里跑测试。

```
克隆自   git@github.com:innightstar/EEL.git
得到     190 个文件，5.45 MB
测试     497 个全绿（6.0 秒）
```

### 换机器 / 灾难恢复

```bash
# 1) 新机器上先放好私钥 ~/.ssh/eel_deploy（或用 GitHub 网页下载 zip，不需要密钥）

# 2) 克隆时必须显式指定密钥——core.sshCommand 是仓库级配置，克隆时还不存在
key="$HOME/.ssh/eel_deploy"
git -c core.sshCommand="ssh -i $key -o IdentitiesOnly=yes" \
    clone git@github.com:innightstar/EEL.git EEL

# 3) 进目录后把密钥固化进本仓库配置
cd EEL
git config core.sshCommand "ssh -i $key -o IdentitiesOnly=yes"

# 4) 验证
python -m unittest discover -s tests -t .   # 应为 497 OK
```

### 备份里**没有**的东西

| 内容 | 为什么不在 | 影响 |
|---|---|---|
| `runs/`（每步 trace） | 体积大，`.gitignore` 排除 | 结论都在 `reports/` 里；trace 可用 `scripts/` 重跑再生 |
| `logs/` | 一次性采集日志 | 可重生成 |
| `~/.dsh/.credentials.yaml` | 本机凭证 | **本来就不该进仓库** |

所以：**结论与代码有备份，原始运行数据没有。** 若要连 trace 一起备份，
应另做归档（打包上传对象存储），不要塞进 git。

## 五、安全说明（重要）

- **不要用账号密码推送**：GitHub 自 2021-08 起已停用密码认证，必须 PAT 或 SSH。
- 任何以明文形式发出去的密码/令牌都应视为已泄漏，**建议立即更换**。
- 本仓库**从未**包含 `~/.dsh/.credentials.yaml`。

## 六、可选的后续

| 项 | 理由 |
|---|---|
| GitHub Actions | 已有 `.github/workflows/test.yml`，首次推送后查看是否全绿 |
| `CITATION.cff` | 若要进论文 |
| 第二个 remote（另一块盘/另一家） | 单点远端仍是单点；多一份更稳 |
