# BlendJob 与 Server

一次 Job 覆盖从读取输入到写回 Blender 的全部工作。本地任务可以逐帧报告进度，推理任务还可以在中途等待 Server。两者都用 Python 生成器保留执行位置。

## 一张静图的移除背景任务

界面从 `RemoveBg.run()` 进入，脚本从 `remove_bg()` 进入。两者执行 `features/remove_bg.py` 中的同一个生成器 `_remove_bg()`。

```mermaid
sequenceDiagram
    participant B as Blender 主线程
    participant R as BlendJob Runtime
    participant S as AI Server
    B->>R: 提交生成器
    R->>B: 立即执行到第一次暂停
    B->>B: 绑定目标，保存原图像素，写入识别图
    B->>R: yield from runtime.call
    R->>S: remove_bg，输入路径和模型参数
    S-->>R: 推理进度
    S-->>R: 完成，返回 alpha.npy 的相对路径
    R->>B: 将 JobResult 送回生成器
    B->>B: 复核绑定，合成 Alpha，写回并记录撤销
    B-->>R: 生成器结束
```

这里的 Runtime 在 Blender 进程中运行。等待推理时，主线程可以继续处理鼠标、重绘和其他任务。`JobResult` 代表**一次 Server 调用**的产物，`job.result` 则是**整个生成器**的返回值。上例中前者提供遮罩文件，后者是脚本传入的物体或节点。

## 生成器的三个出口

| 生成器中的语句 | Runtime 的处理 |
| --- | --- |
| `yield (progress, message)` | 更新进度，把控制权交回 Blender，下一次调度时继续 |
| `yield from runtime.call(name, parameters)` | 提交可序列化的参数，等 Server 成功返回后从原处继续 |
| `return value` | 结束任务。API 把值交给调用者，`JobOperator.run()` 返回提示文字或 `None` |

`runtime.submit()` 接收尚未开始执行的生成器。提交时立即执行第一段代码，目标和输入可以在下一个 Blender 事件到来前确定。Lite 的本地立体裁切就在这一步完成。

## 结果顺序和取消

两次移除背景任务 A、B 按顺序提交。若 A 已拿到推理结果，还在逐帧保存序列，即使 B 已经推理完，Runtime 也会暂存 B 的成功结果。等 A 结束后，B 才恢复执行。纯本地任务可以在此期间继续推进。

`JobsPanel` 通过 `runtime.draw_jobs()` 列出未完成的任务。每行的取消按钮作用于该任务，Esc 作用于最早提交且正在运行的任务。

| 结束状态 | 发生的事 |
| --- | --- |
| `succeeded` | 生成器正常返回，结果保存在 `job.result` |
| `failed` | 记录 `job.error`，清空结果 |
| `cancelled` | 取消请求生效，关闭生成器，释放临时输入 |

需要跨越 `yield` 保留的临时文件放在 `with` 或 `try/finally` 中。生成器因失败或取消而关闭时，这些清理代码仍会运行。`on_done` 在任务结束后收到 Job，回调自身的异常由 BlendJob 记入日志，已完成的任务保持原状态。

## Server 函数

`server/__init__.py` 通过 `@server.function` 注册可调用的函数。Server 用 `context.progress()` 报告进度，在阶段切换和推理分块之间调用 `context.check_cancelled()`。

| 请求 | Server 内的实现 |
| --- | --- |
| `remove_bg`、`upscale_image` | `functions.py` 逐帧处理图像 |
| `generate_depth_plane_geometry`、`generate_cutout_artifacts` | `geometry/prediction_artifacts.py` 生成透视深度和法线 |
| `generate_panorama_geometry` | `geometry/panorama.py` 融合多个视角 |
| `download_model`、`download_required_models` | `model_manager.py` 校验和下载模型 |

文件格式、通道含义和清理范围见 [Job 产物](outputs.md)。环境安装和模型卸载走独立的 Operation，详见 [AI 环境管理](features/ai-setup.md)。
