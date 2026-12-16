# BlendJob 与 Server

## 同一个任务里的本地处理和推理

Lite 在 `__init_lite__.py` 创建 `JobRuntime("anyimage")`。完整版在 `runtime.py` 为同一个命名空间配置存储目录、Python 3.12 环境和安装回调。两个入口都从自己的 Runtime 导出 `JobOperator`，并随扩展注册和注销 Runtime。两个版本安装后即可使用本地任务。完整版额外注册 AI 工具，首次推理前由用户配置 Server。

业务 Operator 继承 `JobOperator, bpy.types.Operator`。用 `poll()` 限定可用目标，按需在 `invoke()` 检查工程是否保存、打开配置引导或调用 `self.execute(context)`。BlendJob 管理 `execute()`、`modal()` 和 `cancel()`，子类只能通过 `run(self, context)` 生成器编排任务。

- 在 Blender 主线程读取数据、捕获目标和参数。每完成一段本地工作，`yield (progress, message)` 上报 0 到 1 的进度，并把控制权交回 Blender。
- 需要推理时，`result = yield from self.call("remove_background", parameters)` 将可序列化的字典交给 Server。恢复执行后用 `result.file(...)` 读取产物，或从 `result.value` 读取返回值。
- 写回前检查目标绑定。用 `with` 或 `try/finally` 管理临时文件，让取消和异常也能释放资源。生成器结束时可返回完成提示。

`common/animation.py` 的 `sequence_input_ready()` 统一检查工程保存状态和视频提帧要求。条件未满足时，工具用一次 `report` 提示全部待办步骤并结束本次操作。用户可从右键菜单执行**提取帧**，该操作只要求已保存工程。**移除背景**和**2倍高清**共用 `ImageEditJob`，在启动 AI 环境前完成检查。

```mermaid
flowchart TD
    A[运行图像处理工具] --> B{输入已就绪？}
    B -->|否| C[提示保存工程或提取帧并停止]
    B -->|是| D[绑定目标并准备静态图或序列输入]
    D --> E[调用 Server 函数并等待结果]
    E --> F[主线程生成结果并校验绑定]
    F --> G[提交图片或序列并记录 Undo]
```

## Server 函数

`server/__init__.py` 用 `@server.function` 注册函数，用 `@server.resource("model_manager")` 提供模型管理器。

| 函数 | 实现与用途 |
| --- | --- |
| `download_model`、`download_required_models` | `server/__init__.py` 下载单个或缺失模型 |
| `remove_background` | `jobs.py` 返回前景遮罩或已合成透明度的 RGBA 序列 |
| `upscale_image` | `jobs.py` 生成 2× 图像 |
| `generate_depth_plane_geometry` | `geometry/prediction_artifacts.py` 生成深度、元数据和法线 |
| `generate_cutout_artifacts` | `geometry/prediction_artifacts.py` 按请求生成深度和法线 |
| `generate_panorama_geometry` | `geometry/panorama.py` 生成全景径向深度、法线和烘焙权重 |

Blender 按偏好设置限制分析尺寸。`media.py` 校验输入、读取序列帧，并写出 NPY 和 EXR。Server 函数在阶段边界和分块推理循环中调用 `context.check_cancelled()`，通过 `context.progress()` 返回进度。Operator 负责清理本次任务的临时输入。

背景移除与放大的函数各自加载一次模型会话，逐帧推理并保存结果。`models/onnx_*.py` 负责各模型的输入转换与推理。[移除背景](operators/remove-background.md)按输入类型选择合成透明度的位置。放大将模型结果缩放为源图的两倍尺寸，并恢复对应尺寸的原图 Alpha。

`geometry/prediction_artifacts.py` 读取 Blender 提交的 RGBA，用 RGB 调用 MoGe。需要深度时，深度贴图和法线贴图共用一次预测，导出时将归一化内参换算为像素单位。仅需法线时直接调用 `infer_normal()`。源 Alpha 按预测尺寸采样，法线贴图按请求的输出尺寸保存。参考深度由 Blender 侧按产物 Alpha 计算，文件协议见 [Job 产物](outputs.md)。

## 界面状态

Any Image 通过 `runtime.state()` 读取统一状态，通过 `runtime.draw_server_controls(layout, setup_operator=SetupAIServer.bl_idname)` 绘制服务器状态与控制按钮。具体状态为 `UNAVAILABLE`、`INSTALLING`、`MIGRATING`、`OFFLINE`、`STARTING`、`IDLE`、`PROCESSING`、`STOPPING`、`ERROR`。Job 完成即释放处理状态。服务器启停或控制异常使用 `ERROR`，普通 Job 失败后回到空闲。

AI 任务按钮使用 `runtime.can_submit()`。服务器停止、启动中、空闲或处理中都可以继续提交。安装和卸载分别判断 `UNAVAILABLE` 与 `IDLE`，未安装时保留配置引导。

完整版和 Lite 共用 3D 视图侧边栏的 `JobsPanel`。有未完成的任务时，面板调用 `runtime.draw_jobs(layout)` 绘制任务列表。每行的 **×** 取消对应任务。BlendJob 按提交顺序选择最早提交且仍在运行的任务，状态栏显示它的进度，**Esc** 也只取消这一项。交互工具自行处理预览期间的取消。

停止或迁移 Server 时，BlendJob 取消依赖 Server 的任务，纯本地任务可以继续运行。

静态图像编辑在首次推进 `run()` 时绑定目标并保留输入快照。重复提交时，每次写回都检查绑定，目标删除或改绑会终止写回。立体裁切使用选区快照创建新物体，写回前检查目标集合。

模型状态直接读取 `runtime.resource("model_manager")`，由 Any Image 绘制已加载模型和卸载入口。

## 模型与缓存

| 用途 | 模型 | Session 分类 |
| --- | --- | --- |
| Depth 与 Normal | MoGe-2 ViT-S / ViT-B Normal、MoGe-3 ViT-L | geometry |
| **移除背景** | BiRefNet Lite、BEN2、BiRefNet HR Matting | background |
| **2倍高清** | Real-ESRGAN WDN、Real-ESRGAN x4plus、HAT Sharper | upscale |

`model_catalog.py` 声明模型 key、Fast/Base/Pro 档位、文件来源、许可、大小和 SHA-256。`model_download.py` 下载并校验。`ModelManager` 在创建 Session 前校验文件，按文件身份缓存校验结果。每类模型保留一个 Session，切换模型或设备时释放该类别的旧 Session。**Unload Models** 释放全部 Session 并保留文件校验结果和错误，下次推理时重新加载模型。关闭 Server 时清空全部缓存。

模型完成一次图片推理后释放 CUDA 临时内存。分块放大在最后一块释放，MoGe-3 的 Refiner 在第三次细化后释放。

环境安装完成后，`post_setup` 在 Blender 主线程调用 `runtime.submit("download_required_models", {"online": bpy.app.online_access})`。Server 从 `DEFAULT_MODEL_KEYS` 读取全部三个默认模型，统一检查并补齐 MoGe-2 ViT-S Normal、BiRefNet Lite 与 Real-ESRGAN General WDN x4v3。Storage Root 默认 `~/.anyimage`，保存环境、模型、Job 产物和日志。设置入口见 [AI 环境管理](operators/ai-setup.md)。

UI 在本地快速检查文件存在性和大小，以 Installed 表示安装状态。加载状态与 `validation_errors` 通过 Runtime 已有资源快照传递。校验失败记录模型 key 和原因，并在 Preferences 提供 Download Again。修复开始时释放目标模型 Session，下载成功后清理其校验错误和失效缓存，其他模型继续使用已有资源。
