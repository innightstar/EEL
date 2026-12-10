# 记忆工具：把读写收成一个接口

## 为什么要有工具

之前只告诉 agent「记忆在这个 jsonl」，让它自己 grep。问题是：

1. 它得懂字段、`superseded_by` 语义才能读对；
2. 它可以直接往文件里写，写出非法 `kind` 或重复记录；
3. 每次都要花一轮工具调用去摸索格式。

于是把读写收口成 **`eel.memory_cli`**：读不用懂格式，写必须过校验。

## 先试了 MCP，没成

按 MCP stdio 写了个 server（`eel/mcp_memory.py`，`initialize` / `tools/list` /
`tools/call` 都验通了），也在 `session/new` 的 `mcpServers` 里挂了：

```json
{"type": "stdio", "name": "eel-memory", "command": "...", "args": [...]}
```

但会话里**始终没有出现这几个工具**（带不带 `type` 都试过）。ACP 侧没把工具挂上，
原因没查到。与其继续猜协议细节，改用一个现在就能用的接口——命令行。
对 agent 来说两者等价（它本来就有 `pwsh`）。

## 用法

```bash
python -m eel.memory_cli search "夜航" --scope private-2651208410
python -m eel.memory_cli list   --scope private-2651208410 --kind fact
python -m eel.memory_cli add    --scope private-2651208410 \
       --kind fact --key "项目" --value "夜航，用 Rust 写的" --confidence 0.9
python -m eel.memory_cli where  --scope private-2651208410
```

`--root` 缺省是 `runs/qq-bot/memory`（bot 的实际数据目录）。

## 每轮注入的说明书（现在是这个版本）

```
[记忆层] scope=private-2651208410，数据在 …\private-2651208410.jsonl
  用工具读写（不要直接改这个 jsonl）：
    python -m eel.memory_cli search "关键词" --scope … --root "…"
    python -m eel.memory_cli list --scope … --root "…" [--kind fact]
    python -m eel.memory_cli add --scope … --root "…" --kind fact --key "短标签" …
  （工作目录：…；kind 只能是五类，写入会过校验与去重）
  上面的 [已知] 只是按关键词挑的几条；不确定用户说过什么时，先 search 再回答。
```

## 实测

```
问：用记忆工具查一下：我的项目叫什么？部署在哪？

答：名字是「夜航」，记忆条目 mem-d6354dd19c6756f2 记的，confidence 0.9。
    语言是 Rust，这条在 mem-f83809dcce6a4d17，confidence 0.95。
    部署位置这块，记忆里只到盘符：mem-0797ca651a170a7a 的原文是
    「『夜航』项目部署在 D 盘。」，confidence 0.9。再往下具体是哪个目录，
    记忆里没有，我也没实际去看过 D 盘，所以给不了。
```

它**自己调了工具**，并且按记录给了 **id 和 confidence**——这些不是猜测，
是工具输出的字段；最后一句也划清了「记录里写的」和「我实际验证的」。

## 校验边界（工具能挡的）

- `kind` 非法 → argparse 直接拒（不进库）
- 缺 `--key` / `--value` → 拒
- 同 key 或内容相似（bigram Jaccard ≥ 0.6）→ 覆盖旧记录，旧行标 `superseded_by`
- scope 隔离：不同 scope 互相看不见

工具**不能**挡的：它写的内容对不对。那要靠抽取质量与人工检查。

## 待办

- MCP 挂载没成，值得单独查一次（看 ACP 侧 `mcpServers` 的校验代码），
  成功后可以把 CLI 换成真正的工具调用。
- `memory_forget`（删除/降权）还没做，现在只能靠 confidence 判断。
