# 探索回流：只把"反复研究"的主题写进 interests

## 之前的问题

`reinforce` 把**每次探索的所有 finding key** 都塞进 `interests`，结果被污染：

- 错查一次 `fact/x` → interests 变成 `Factur-X的定义 / Factur-X与ZUGFeRD的关系 / 技术形态与标准符合性 / Factur-X版本发布`
- 查了一次 `你是fw吧` → interests 变成 `中文网络用语 fw = 废物 / 英文网络俚语 FW = fuck with…`

**一次性的探索不等于"我在意"**。

## 新规则

`SelfStory` 增加 `topic_counts`：

```
reinforce(story, topic=研究主题, resolved=解掉的缺口, threshold=2)
  topic_counts[主题] += 1
  达到 2 次 → 才进入 interests（新的在前、去重、最多 4 条）
  learned（finding 的 key）不再影响 interests
```

两个写回点（记忆类缺口直接命中、web/local 探索完成）都会传 `topic`。

## 顺手清理

- 自画像 `interests` 清空（Factur-X 四条是污染）
- `story` 里两句 fact/x 相关叙述删掉
- `topic_counts` 重置为空
- 版本 50 → 51

现在 story 只剩正常内容（聊天记录、风格偏好），interests 为空，等真正反复研究的主题出现再增长。

## 测试

`tests/test_selflog.py` 的 reinforce 用例重写：
- 一次性 learned 不进 interests
- 同一 topic 两次 → 进 interests（归一化后是 `sqlite-vec是什么`）
- topic_counts 持久化
- 解掉的缺口移除、未解保留
- interests 上限 4

## 还要注意

- **`selfstory.update()`（重写自画像）不经过阈值**：模型整理材料时仍可能自己列出一次性主题。
  这次清掉了，但下次 sleep 巩固重写时可能出现同类问题——要彻底解决，得让 `update` 也做阈值过滤。
