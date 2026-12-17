# AI 环境管理

完整版将推理环境和模型保存在 `.anyimage/` 下。`features/ai_setup.py` 处理目录选择、联网权限和下载请求，BlendJob 安装独立的 Python 环境，Server 负责校验和加载模型。

## 环境装好后还有一次模型下载

`setup_ai_server()` 返回的 Operation 跟踪环境安装。安装成功后，`runtime.py` 的 `prepare_models()` 通过 `post_setup` 回调提交独立的下载 Job。Server 按 `DEFAULT_MODEL_KEYS` 逐个校验文件，补齐缺失或损坏的模型。

因此，环境安装成功后，模型仍可能在下载。`ai_status()` 区分这几种状态。

| 字段 | 含义 |
| --- | --- |
| `environment_ready` | BlendJob 已准备好运行环境 |
| `missing_models` | 默认模型中，文件缺失、大小不符或有校验错误的模型键 |
| `ready` | 环境就绪且默认模型已齐备 |

默认模型分别是 MoGe-2 ViT-S Normal、BiRefNet Lite 和 Real-ESRGAN General WDN x4v3。单个工具检查偏好设置里实际选中的模型。例如默认模型已齐备，用户又将移除背景切换到了 BEN2 Base。此时 `ready` 仍为真，移除背景会单独检查 BEN2 Base 是否已安装。

## 文件校验与内存缓存

Blender 端按文件大小快速检查安装状态，并读取 Server 报告的校验错误。`server/model_manager.py` 在加载模型时核对 SHA-256。大文件的校验结果可以复用，刚写入的文件会重新计算摘要，以免短时间内的连续写入共用同一时间戳。

每类模型只保留一个推理会话。更换模型或设备时释放该类的旧会话。`unload_models()` 在 Server 空闲时释放所有会话，保留文件校验缓存。关闭 Server 时一并清空缓存。
