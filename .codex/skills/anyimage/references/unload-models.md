# Unload Models · 释放模型内存

建模完成、准备渲染且需要释放推理占用时，等 `anyimage.runtime.state() == "IDLE"` 再调用 `anyimage.unload_models(on_done=finished)`。

返回 BlendJob Operation。在 `finished(operation)` 中检查 `operation.state` 和 `operation.error`。本地模型文件会保留，下次推理时重新加载。
