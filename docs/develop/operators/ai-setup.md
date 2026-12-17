# AI 环境管理

`features/ai_setup.py` 提供 AI 环境安装、模型下载、偏好设置和模型缓存释放入口。环境与服务器生命周期由 BlendJob 管理。

## 执行过程

```mermaid
flowchart TD
    Entry[选择 Server Location] --> Preview[检查目标环境与缺失模型]
    Preview --> Setup[runtime.setup 准备或采用目标环境]
    Setup --> Callback[post_setup 回调]
    Callback --> Download[提交 download_required_models]
    Download --> Ready[校验并补齐默认模型]
```

`SetupAIServer` 在 Runtime 状态为 `UNAVAILABLE` 时可用。安装环境和手动下载模型前，`check_online_access()` 检查 Blender 的联网权限。用户选择目标目录后，对话框预览环境是否已安装、缺失模型及下载量，Runtime 在执行时重新校验目录。

## 安装独立环境

`SetupAIServer.execute()` 调用 `setup_ai_server()`。该函数通过 `runtime.setup()` 启动安装并返回 BlendJob 的 Operation。`use_mirror` 决定 uv、Python 和安装包的下载源，模型使用模型目录中声明的来源。

环境安装成功后，`runtime.py` 的 `prepare_models()` 作为 `post_setup` 回调，在主线程通过 `runtime.submit(request_required_models(runtime))` 单独提交模型下载 Job。用 `ai_status()["ready"]` 检查环境和默认模型是否都已就绪。

## 下载模型

`DownloadModel` 和 `DownloadRequiredModels` 在 `run(context)` 中执行与 Python API 共用的生成器，通过 `yield from runtime.call(...)` 调用 Server 的 `download_model` 或 `download_required_models`。后者从 `DEFAULT_MODEL_KEYS` 读取三个默认模型，校验文件并下载缺失或损坏的模型。

下载函数在 `server/__init__.py` 通过 `@server.function` 注册。`server/model_catalog.py` 保存模型名称、文件和来源，`server/model_download.py` 下载并校验文件，`server/model_manager.py` 管理模型目录与已加载 Session。下载进度和错误通过同一套 BlendJob Runtime 返回 Blender。

## 设置与模型缓存

`OpenAIEnvironmentSettings` 打开扩展首选项。`UnloadModels` 在 Server 空闲时调用 `unload_models()`。该函数返回 `runtime.clear_resource("model_manager")` 创建的 Operation。缓存释放后，下次推理从模型目录重新加载。

界面在环境缺失时提供 `SetupAIServer`，在默认模型未齐时提供 `DownloadRequiredModels`。模型选择项由 `ai_preferences.py` 读取静态目录。
