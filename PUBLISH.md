# 发布清单

推到 GitHub 之前逐条过一遍。**每条都是实测过的事实，不是模板。**

## 一、已完成

- [x] `eel-replica` 是**独立仓库**（不是父 workspace 的子目录），`git rev-parse --show-toplevel` 指向自身
- [x] 工作区干净，48 个提交，`size-pack` 仅 205 KiB
- [x] `.gitignore` 覆盖 `__pycache__/`、`*.py[cod]`、`.venv/`、`runs/`、`logs/`
- [x] 全仓密钥扫描：**无密钥值泄漏**（扫描 186 个文件，只命中 `.credentials.yaml` 这个**路径字符串**）
- [x] 环境特定信息已脱敏：`reports/dsh-interface.md` 里的绝对路径改为 `<安装目录>` / `~/.dsh`
- [x] 测试全绿：`python -m unittest discover -s tests -t .`（497 个）
- [x] `python examples/demo.py` 可跑通

## 二、需要你决定的三件事

### 1. 抓取的语料要不要进公开仓库

`data/skillhub/*.jsonl` 共 4.6 MB，是从 SkillHub API 抓的**第三方技能元数据**
（名字、描述、下载量等）。

- **含**：读者能直接复现统计报告；风险是第三方内容与 ToS。
- **不含**：需重写历史（这些文件已经在多个提交里），
  `git filter-repo --path data/skillhub --invert-paths`。
  单纯 `git rm --cached` **没用**——历史里还有。

现成的替代：`scripts/fetch_skillhub.py` 可重新抓取，报告里有采集时点。

### 2. 许可证

仓库当前**没有 LICENSE**。没有许可证 = 默认保留所有权利，别人不能合法使用。

- [ ] MIT（最省事，工程/研究项目常用）
- [ ] Apache-2.0（带专利授权）
- [ ] 暂不加

### 3. 仓库名与可见性

- 建议名：`eel-replica`
- 建议可见性：**先 private**，等你看过一遍 `ARCHITECTURE.md` 再决定要不要 public

## 三、推送命令

```bash
# 1) 建仓（网页或 gh CLI）
gh repo create eel-replica --private --source . --remote origin

# 2) 分支改名（GitHub 默认 main）
git branch -M main

# 3) 推送
git push -u origin main
```

没有 `gh` 的话：

```bash
git branch -M main
git remote add origin git@github.com:<你的账号>/eel-replica.git
git push -u origin main
```

## 四、推送后建议补的东西

| 项 | 为什么 |
|---|---|
| `LICENSE` | 见上，没有它别人不能合法用 |
| CI（GitHub Actions 跑一遍测试） | 现在是人工跑的，497 个测试 8 秒就能跑完，适合做门禁 |
| `CITATION.cff` | 如果这份东西要进论文 |

## 五、不要推的东西

- `~/.dsh/.credentials.yaml`（本机凭证，从未进过仓库，**不要**为了"能跑"加进来）
- `runs/`（已被 ignore；里面是 trace，体积大且含本机路径）
