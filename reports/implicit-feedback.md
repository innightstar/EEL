# 隐式反馈：把每轮的"弦外之音"变成信号

## 你说得对

用户下一句话常常是对上一轮回复的评价——「太长了」「不对」「别吐槽」「谢谢」
——不用额外问，它就藏在对话里。

## 取出来的信号

`eel/implicit_feedback.py`：

| 用户这句话 | signal | 目标 | 置信度 |
|---|---|---|---|
| 太长了/啰嗦/废话 | complaint | length | 0.8 |
| 太短了/敷衍 | complaint | length | 0.7 |
| 别吐槽/少吐槽 | complaint | tone | 0.8 |
| 别插话/别主动 | complaint | initiative | 0.8 |
| 不对/错了/你搞错了 | correction | accuracy | 0.85 |
| 谢谢/好/嗯 | praise | general | 0.4（弱） |
| 换问法再问一遍 | reask | accuracy | 0.25（弱） |

原则：

- **一句只取最显眼的一条**；超过 120 字的话不做评价（那是正文不是反馈）
- 每条带证据原句、置信度、上一轮回复，写 `runs/qq-bot/feedback.jsonl`
- **只调行为层**（mood/energy），**不自动改设定**——风格变更仍走 `setting` 提案

## 实测

```
第一轮：介绍下你自己
→ 我是 EEL 的对话端，住在 DSH 里的那条鲸…

第二轮：太长了
→ 收到，以后更短。…
```

```
[反馈] complaint/length conf=0.8 证据=太长了
feedback.jsonl: {"kind": "complaint", "target": "length",
  "valence": -0.6, "confidence": 0.8, "evidence": "太长了",
  "prev_reply": "我是 EEL 的对话端…", "scope": "private-2651208410"}
```

### 训练用途（想清楚再走）

- 现在**不是训练数据**，是**奖励信号**：能调行为阈值、门控、排序器、设定提案优先级
- 攒够了能训练的是**判断器 / reranker / 本地小模型**，不是对话大模型（我们没有其权重）
- 一条「嗯」权重只有 0.4，不能拿它当"答对了"的证据

## 一个事故（已修复）

我用 `write` 覆盖了**已存在的 `eel/feedback.py`**（那是 `ModelFeedback`，EEL 的模型反馈层），
`tests/test_feedback.py` 同样被覆盖。已从 git 恢复，新代码改名为
`eel/implicit_feedback.py`，测试改名为 `test_implicit_feedback.py`。
全量测试 1366 项通过。

教训：写新模块前先 `git ls-files` 看有没有同名文件。
