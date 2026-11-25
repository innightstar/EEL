"""EEL 复刻骨架。

**这个包不做 eager import。** 原因是结构性的：`eel.serve`（推理期）必须能在
不加载任何训练期模块的情况下工作——这是"AgentSet 可独立部署"的断言。

模块按职责分三组，依赖方向是单向的：

    kernel 视角 : model · verify · tools
    factory     : trace · ablation · runner · reuse · ledger · admission
                  · distill · conflicts · lifecycle · graph · closure · store
    agentset    : manifest · serve

    factory → kernel ← agentset

`eel.serve` 只引 kernel。任何在 serve 里 import factory 模块的改动都会让那条
断言失效——有测试专门用 AST 扫这个文件的 import 列表。
"""

__version__ = "0.3.0"
