# 开发与发布

仓库使用 CPython 3.11 与 `bpy==4.5.3` 测试 Blender 代码；AI Server 使用 `runtime.py` 声明的独立 Python 3.12 Environment。

```bash
uv sync
uv run --group blender --group ai pytest
```

## 测试组织

| 测试范围 | 文件 |
| --- | --- |
| 扩展注册、设置、安装和 Job 交互 | `test_addon_registration.py`、`test_preferences.py`、`test_ai_setup.py`、`test_queued_image_jobs.py` |
| **重设画框**、**局部显隐**、**透视校正**、**面片**、**立体裁切** | 对应 `test_*_tool.py`、`test_*_operators.py` 与对象、投影、网格测试 |
| 图像身份、Alpha、材质与 Undo | 图像编辑集成、共享替换、材质适配与 Undo 测试 |
| 动图与序列清理 | `test_animated_media.py`、`test_frame_tool.py`、`test_clean_sequences.py` |
| Server | `test_job_server.py`、`test_input_validation.py`、`test_prediction_artifacts.py`、`test_upscale_jobs.py` |
| 模型 | `test_model_manager.py`、下载、推理与各 ONNX 模型测试 |
| 节点资产 | 布局与接口等价、几何求值、**立体裁切**与临时属性清理 |
| 工具与包协议 | 扩展 Manifest、打包、模型同步与节点构建流程 |

Blender Stub 共用 `tests/support/blender.py`；Server 和实际 Blender 几何 fixture 按使用范围存放在对应 support 模块。测试命名描述功能、触发条件与可观察结果。

## 发布命令

| 命令 | 职责 |
| --- | --- |
| `uv run pack` | 生成 Windows、macOS arm64、Linux 扩展包 |
| `uv run pack -l -p windows-x64` | 为 Windows x64 同步本地扩展 wheel 与 Manifest |
| `uv run --group blender omoonodes build` | 从 `nodes/` 构建并校验节点资产库 |
| `uv run --group blender pytest tests/nodes` | 验证节点行为与保存资产 |
| `uv run --group models model sync` | 准备、校验并上传模型声明的文件 |
| `uv run --group docs docs dev` | 本地预览文档 |
| `uv run --group docs docs build` | 本地构建当前版本系列并更新 latest |
| `uv run --group docs docs deploy` | 发布当前版本系列并更新 latest |

节点库生成于 `dist/b45/O_AnyImage/`；测试与打包前，将其中的 `O_AnyImage.blend` 复制到 `src/anyimage/assets/`。完整流程见[节点资产](node-assets.md)。

`tools/pack.py` 从 `pyproject.toml` 读取直接依赖，按平台为 Blender 的两个 Python 版本下载并核对 wheel。完整版和 Lite 都随包提供 BlendJob 和 materialyoucolor，使用 Blender 内置的 NumPy、OpenImageIO 和 mathutils。

打包使用 `pip download --no-deps`。materialyoucolor 声明了 Pillow 依赖，扩展只调用可独立运行的量化和评分接口。`tests/tools/test_editions.py` 在禁用 Pillow 和 SciPy 导入的环境中验证两个版本。独立 Server 和开发测试环境各自安装 Pillow 和 SciPy。

产物分别命名为 `AnyImage.v<version>.<platform>.zip` 和 `AnyImage_Lite.v<version>.<platform>.zip`，写入 `dist/`。本地 BlendJob wheel 内容变化后运行 `uv lock --refresh`，并核对锁文件、Manifest 与打包测试。

`tools/models/cli.py` 根据模型目录选择上游 ONNX 或本地导出流程；`tools/models/realesrgan_export.py` 将 Real-ESRGAN general WDN 权重导出为 ONNX，MoGe-3、HAT 与 BiRefNet 使用各自的独立导出脚本。文件校验依据声明大小和 SHA-256，上传使用逐文件复制。`uv run --group models model prepare` 用于本地准备。

## CI 与文档导航

```mermaid
flowchart TD
    A[main push 或 Pull Request] --> B[test.yml 构建节点资产并运行测试]
    C[v 前缀 Tag] --> D[release.yml 核对版本、打包并校验 ZIP]
    D --> E[创建包含三个平台完整版和 Lite 包的草稿 Release]
```

站点导航由 `mkdocs.yml` 显式维护，页面移动时同步导航和相对链接。节点资产的脚本职责及检查入口见[节点资产](node-assets.md)。
