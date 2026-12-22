# AI 环境管理

完整版将推理环境和模型保存在 `.anyimage/` 下。`features/ai_setup.py` 处理目录选择、联网权限和下载请求，BlendJob 安装独立的 Python 环境，Server 负责校验和加载模型。

## 环境装好后还有一次模型下载

`setup_ai_server()` 返回的 Operation 跟踪环境安装。安装成功后，`runtime.py` 的 `prepare_models()` 通过 `post_setup` 回调检查默认模型。文件缺失、大小不符或已报告校验错误时，插件提交独立的 Job 下载对应模型。

默认模型是 MoGe-2 ViT-S Normal、BiRefNet Lite 和 Real-ESRGAN General WDN x4v3。环境就绪时，模型仍可能在下载。`ai_status()` 分别返回环境和模型的状态。

| 字段 | 含义 |
| --- | --- |
| `environment_ready` | BlendJob 已准备好运行环境 |
| `models` | 按模型键索引的记录，每项包含 `key`、`installed` 和 `validation_error` |

将[移除背景](remove-bg.md)切换到 Pro 后，工具会检查 BEN3 是否可用。可在插件偏好设置中下载，也可以通过 `download_model("BEN3")` 提交下载任务。脚本可用 `ai_status()["models"]["BEN3"]` 查看安装状态和校验错误。

## 文件校验与内存缓存

Blender 端按文件大小快速检查安装状态，并读取 Server 报告的校验错误。`server/model_manager.py` 在加载模型时核对 SHA-256。大文件的校验结果可以复用，刚写入的文件会重新计算摘要，以免短时间内的连续写入共用同一时间戳。

每类模型只保留一个推理会话。更换模型或设备时释放该类的旧会话。`unload_models()` 在 Server 空闲时释放所有会话，保留文件校验缓存。关闭 Server 时一并清空缓存。
