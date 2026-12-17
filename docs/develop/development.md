# 开发与发布

## 环境与测试

仓库使用 CPython 3.11 和 `bpy==4.5.3` 测试 Blender 代码。AI Server 使用 `src/anyimage/runtime.py` 声明的独立 Python 3.12 环境。

```bash
uv sync
uv run --group blender build-assets
uv run --group blender --group ai pytest
```

首次测试或修改节点后运行 `build-assets`。它调用 `omoonodes build`，将 `dist/b45/O_AnyImage/O_AnyImage.blend` 复制到 `src/anyimage/assets/`。节点组的单独验证见[节点资产](node-assets.md)。

| 目录 | 覆盖范围 |
| --- | --- |
| `tests/anyimage/` | 注册、设置、菜单、翻译和面板 |
| `tests/anyimage/features/` | 各功能的 Operator、Python API、任务回调、撤销与取消 |
| `tests/anyimage/common/` | 图片读写、共享引用、材质、投影和采样 |
| `tests/ai/` | 模型管理、ONNX 推理、图像处理和几何产物 |
| `tests/nodes/` | 节点接口、布局、几何求值和属性协议 |
| `tests/tools/` | 打包、版本切换、模型与文档工具 |

`tests/support/` 存放共用测试辅助代码，`tests/support/blender.py` 提供 Blender Stub。

## 扩展打包

`tools/pack.py` 从 `pyproject.toml` 读取依赖。所有平台和两个版本共用从 PyPI 下载的 BlendJob 通用 wheel，NumPy 由 Blender 提供。

| 命令 | 用途 |
| --- | --- |
| `uv run pack -l -p windows-x64` | 同步本地完整版的 wheel 和 Manifest |
| `uv run pack` | 构建节点资产并打包 Windows x64、macOS arm64、Linux x64 的两个版本 |
| `uv run --group blender python -m tools.validate_extensions` | 校验扩展归档 |

`tools/editions.py` 选择各版源文件、注册入口、API 与 Runtime。打包结果写入 `dist/`，分别命名为 `AnyImage.v<version>.<platform>.zip` 和 `AnyImage_Lite.v<version>.<platform>.zip`。更新依赖后核对 `uv.lock`、`blender_manifest.toml` 及 `test_pack.py`、`test_editions.py` 的测试结果。

## 模型与文档

| 命令 | 用途 |
| --- | --- |
| `uv run --group models model prepare` | 按模型目录下载或导出 ONNX，核对大小和 SHA-256 |
| `uv run --group models model sync` | 准备并校验模型后，用 rclone 逐文件上传到 R2 |
| `uv run --group docs docs dev` | 本地热更新预览 |
| `uv run --group docs docs build` | 在本地 `gh-pages` 构建当前版本系列并更新 `latest` |
| `uv run --group docs docs deploy` | 构建并推送到 `omoolab` 远端 |

`tools/docs.py` 按 `pyproject.toml` 的主、次版本生成 `x.y.x` 系列标识。站点导航由 `mkdocs.yml` 维护，移动页面时同步修改导航和相对链接。

## 持续集成

`test.yml` 在推送到 `main` 或向其提交 Pull Request 时构建节点资产，运行插件、节点和工具测试，跳过 EEVEE 用例。`release.yml` 在推送 `v` 前缀标签时核对项目版本，打包并校验六个 ZIP，创建草稿 Release。
