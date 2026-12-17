# Download Model · 下载指定模型

从 `anyimage.ai_status()["models"]` 查找需要的模型键。确认下载已获授权且 Blender 允许联网，用 `anyimage.download_model(key)` 下载单个模型。例如 BiRefNet Lite 的键是 `"BIREFNET_LITE"`。

任务返回模型键。实际推理使用偏好设置里选定的模型，下载后核对选择是否符合用户要求。
