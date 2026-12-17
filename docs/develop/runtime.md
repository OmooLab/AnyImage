# BlendJob 与 Server

## 任务入口

`runtime.lite.py` 创建 `JobRuntime("anyimage")`，负责本地任务。完整版的 `runtime.py` 还配置了存储目录、独立的 Python 3.12 环境和安装回调。

| 调用方式 | 入口和返回值 |
| --- | --- |
| 界面任务 | Operator 继承 `JobOperator, bpy.types.Operator`，在 `run(self, context)` 中执行生成器，返回完成提示或 `None` |
| 脚本任务 | `runtime.submit(steps, on_done=...)` 接收尚未启动的生成器，返回 Job。生成器的返回值写入 `job.result` |
| Server 调用 | 在生成器内用 `result = yield from runtime.call(name, parameters)`，恢复执行时得到 `JobResult` |

以移除背景为例，界面的 `RemoveImageBackground.run()` 与脚本的 `anyimage.remove_background(target)` 都使用 `features/remove_background.py` 中的 `remove_background_job()`。前者从编辑器上下文选取目标，后者使用传入的对象或节点。同步操作直接调用功能函数，详见 [Python API](api.md)。

## 执行与取消

1. Runtime 立即推进生成器，主线程在首次暂停前绑定目标、读取设置并准备输入。能一次完成的任务会立即返回已完成的 Job。
2. 本地逐帧处理用 `yield (progress, message)` 报告进度并交还控制权。`progress` 取 0 到 1。
3. 调用 Server 时传入可序列化的普通字典。推理完成后，用 `result.file(key)` 获取文件路径，或用 `result.value` 读取元数据。
4. 主线程复核目标并提交结果。用 `with` 或 `try/finally` 管理临时文件，任务取消或失败时一并释放。

界面通过 `poll()` 限定可用目标，按需在 `invoke()` 检查输入和环境。BlendJob 管理 `execute()`、`modal()` 与 `cancel()`。`JobsPanel` 调用 `runtime.draw_jobs(layout)`，每行的 **×** 取消对应任务。状态栏优先显示最早提交且正在运行的任务，**Esc** 可取消该任务。

## Server 函数

`server/__init__.py` 用 `@server.function` 注册函数。Server 通过 `context.progress()` 报告进度，在阶段边界和分块推理循环中调用 `context.check_cancelled()`。文件格式见 [Job 产物](outputs.md)。

| 函数 | 实现与用途 |
| --- | --- |
| `download_model`、`download_required_models` | `model_manager.py` 下载单个模型或补齐默认模型 |
| `remove_background`、`upscale_image` | `jobs.py` 逐帧移除背景或放大到两倍尺寸 |
| `generate_depth_plane_geometry`、`generate_cutout_artifacts` | `geometry/prediction_artifacts.py` 按请求生成深度、内参和法线 |
| `generate_panorama_geometry` | `geometry/panorama.py` 融合多视角预测，生成径向深度、法线和烘焙权重 |

## 环境与模型

完整版默认将环境、模型、Job 产物和日志保存在 `~/.anyimage`。安装完成后，`post_setup` 回调 `prepare_models(runtime)` 调用 `runtime.submit(request_required_models(runtime))`。这个生成器调用 Server 的 `download_required_models`，按 `DEFAULT_MODEL_KEYS` 补齐默认模型。

| 用途 | 默认模型 | 可选模型 |
| --- | --- | --- |
| 深度与法线 | MoGe-2 ViT-S Normal | MoGe-2 ViT-B Normal、MoGe-3 ViT-L |
| 移除背景 | BiRefNet Lite | BEN2 Base、BiRefNet HR-matting (CPU) |
| 2倍高清 | Real-ESRGAN General WDN x4v3 | Real-ESRGAN x4plus、HAT Sharper |

`server/model_catalog.py` 声明模型档位、文件大小与 SHA-256。`ai_status()` 结合环境状态、本地文件大小和 Server 校验错误判断默认模型是否就绪。`ModelManager` 在加载时校验文件并缓存校验结果，每类模型保留一个 Session，切换模型或设备时释放该类旧 Session。

`runtime.resource("model_manager")` 提供已加载模型和校验错误的快照。校验失败时可在偏好设置中重新下载。**Unload Models** 释放 Session 并保留校验结果，关闭 Server 则清空缓存。

`runtime.state()` 提供服务器状态，`runtime.can_submit()` 判断能否排队。停止、重启或迁移 Server 时，BlendJob 取消依赖 Server 的任务，纯本地任务继续运行。安装和控制入口见 [AI 环境管理](operators/ai-setup.md)。
