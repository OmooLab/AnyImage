# AI Status · 检查 AI 状态

首次使用 AI 功能或任务提示缺模型时，用 `status = anyimage.ai_status()` 同步读取状态。

- `environment_ready` 为假时，先[设置服务器](setup-ai-server.md)。
- 环境已就绪且 `missing_models` 非空时，[补齐默认模型](download-required-models.md)。
- `ready` 表示环境和默认模型可用。使用自选模型时，另查 `status["models"][key]` 的 `installed` 和 `validation_error`。
