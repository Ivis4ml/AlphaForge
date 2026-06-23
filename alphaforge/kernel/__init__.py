"""kernel —— 运行时基座层（唯一允许产生外部副作用的层）。

本层是整个 alphaforge 中唯一被允许执行以下操作的代码区域：

- LLM / MCP 调用（封闭的 ``claude -p`` 子进程、HTTP API 客户端）；
- 网络访问（requests 直连数据源 / 模型端点）；
- 子进程（subprocess）派生；
- 文件型副作用与事件流（events.jsonl 追加写、运行取消标志）。

设计意图：把所有不确定性与外部依赖收敛到 kernel/，使 core 与 market 等下层保持
纯函数、可离线单测；上层 apps 通过 kernel 暴露的窄接口间接触发这些副作用，自身不直接
import 子进程或网络库。据此，封闭 CLI（sealed_cli）中的派遣 LLM 只负责推理与工具选择，
绝不直接读写文件或执行代码。

依赖约束：
- kernel/ 可 import ``alphaforge.core.*``、``alphaforge.config``、标准库、numpy、pandas；
- kernel/ 是允许 subprocess / network 的层；
- kernel/ 不得 import ``alphaforge.apps``，亦不在此 import providers / market（运行时基座
  仅提供机制，不耦合具体数据供应商或市场实现）。
"""
