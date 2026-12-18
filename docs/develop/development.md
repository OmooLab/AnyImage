# 开发与发布

项目有三类发布产物。扩展 ZIP 交给 Blender 安装，模型文件由 AI Server 按需下载，文档站按插件的主、次版本维护。三者分别发布。

## 本地环境

仓库使用 Python 3.11。`blender` 依赖组提供 bpy 和 OmooNodes，`ai` 组提供推理测试所需的 ONNX Runtime。用户安装的 AI Server 另用 `src/anyimage/runtime.py` 声明的 Python 3.12 环境。

首次运行测试前先构建[节点资产](node-assets.md)。测试会从插件目录载入生成的 `O_AnyImage.blend`。

```bash
uv sync
uv run --group blender build-assets
uv run --group blender --group ai pytest
```

### 按改动选测试

| 改动 | 对应测试 |
| --- | --- |
| 类型注册、菜单、翻译、偏好设置 | `tests/anyimage/` 下的入口和界面测试 |
| 单个功能、API、撤销、取消 | `tests/anyimage/features/` |
| 图像读写、材质、坐标与采样 | `tests/anyimage/common/` |
| 模型管理、推理和 Server 产物 | `tests/ai/` |
| 节点布局、属性和几何求值 | `tests/nodes/` |
| 打包、版本差异、文档和模型工具 | `tests/tools/` |

`tests/conftest.py` 在导入 bpy 前指定空的用户配置目录。`pyproject.toml` 中的 `--assert=plain` 保留原生断言，避免 bpy 退出时因断言重写而崩溃。验收时同时检查测试结果和进程退出码。

## 扩展包

`tools/pack.py` 从 `pyproject.toml` 读取版本和依赖。NumPy 由 Blender 提供，BlendJob 使用通用 wheel。三个平台共用同一份 wheel 和节点资产，平台标识写进各自的 Manifest。

```text
dist/
├── AnyImage.v<version>.<platform>.zip
└── AnyImage_Lite.v<version>.<platform>.zip

platform = windows-x64 | macos-arm64 | linux-x64
```

| 命令 | 写入或检查的内容 |
| --- | --- |
| `uv run pack -l -p windows-x64` | 同步本地完整版的 `wheels/` 和 `blender_manifest.toml` |
| `uv run pack` | 重建节点资产，按[版本入口](architecture.md)组装六个 ZIP |
| `uv run --group blender python -m tools.validate_extensions` | 对照当前源码核验文件清单、内容、Manifest 和 wheel，再调用 Blender 的扩展校验器 |

变更依赖时，同步检查 `uv.lock` 和本地 Manifest。`tests/tools/test_pack.py` 覆盖打包规则，`test_editions.py` 覆盖两个版本的源码选择和导入行为。

### GitHub Actions

- **推送到 main 或向 main 提交 PR**。`test.yml` 在 Linux 上构建节点资产，运行插件、节点和工具测试。EEVEE 用例和 `tests/ai/` 由本地测试覆盖。
- **推送 v 开头的标签**。`release.yml` 先比对标签和 `pyproject.toml` 的版本。版本一致后构建并校验六个 ZIP，将它们附在同一个草稿 Release 中。

## 模型与文档

`server/model_catalog.py` 记录模型文件的大小和 SHA-256。`tools/models/` 负责准备和上传，用户端的[模型管理器](features/ai-setup.md)用同一份目录校验下载结果。

| 目标 | 本地准备 | 对外发布 |
| --- | --- | --- |
| 模型 | `uv run --group models model prepare` 下载或导出 ONNX 并校验 | `uv run --group models model sync` 准备模型后通过 rclone 上传到 R2 |
| 文档 | `uv run --group docs docs build` 在本地 `gh-pages` 提交当前版本 | `uv run --group docs docs deploy` 更新版本并推送到 GitHub 的 `gh-pages` 分支 |

日常改文档用 `uv run --group docs docs dev` 热更新预览。导航在 `mkdocs.yml`。`tools/docs.py` 按主、次版本生成 `x.y.x` 系列标识，构建和发布都更新 `latest`。
