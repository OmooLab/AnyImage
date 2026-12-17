# Set Up Server · 设置 AI 服务器

[检查状态](ai-status.md)确认环境缺失后，向用户说明安装位置和联网下载内容。获得授权且 Blender 允许联网时，用 `anyimage.setup_ai_server(on_done=finished)` 按偏好设置安装。可用 `location` 指定目录，用 `use_mirror=True` 启用国内镜像。

返回 BlendJob Operation。回调 `finished(operation)` 中检查 `operation.state` 和 `operation.error`。安装成功会自动提交默认模型下载，等下载结束并确认 `ready` 后再运行 AI 任务。
