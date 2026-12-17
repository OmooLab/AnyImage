# 程序架构

Any Image 的界面和 Python API 都在 Blender 主线程运行。图像编辑、网格创建、材质和撤销由 Blender 处理。完整版把模型推理交给独立的 Python 进程。

## 执行路径

```mermaid
flowchart TD
    ui["Blender 界面<br/>Operator 读取上下文"] --> logic["features/ 准备输入并执行功能"]
    api["Python 脚本<br/>公开函数接收目标"] --> logic
    logic -->|本地计算| write["Blender 主线程写回场景"]
    logic -->|BlendJob 传递参数和文件路径| server["server/ 推理并写出文件"]
    server -->|返回产物路径和元数据| write
```

以静图[移除背景](features/remove-bg.md)为例，Blender 保存目标绑定和原图像素，Server 读取输入文件、生成前景遮罩。任务返回后，Blender 通过 [`common/` 中的图像函数](common.md)核对绑定，再将遮罩乘入原图的 Alpha。物体、节点和材质引用始终留在 Blender 进程中。

## 工具与 Operator

`tools.py` 的 `WorkSpaceTool` 声明图标、快捷键和工具设置。`bl_operator` 指向接收鼠标事件的 Operator。是否还需要另一个 Operator，取决于手势结束后要执行的工作。

| 工具 | 接收手势 | 确认后 |
| --- | --- | --- |
| [局部显隐](features/mask.md) | `Mask` | 在同一 Operator 中把选区写入 Alpha |
| [透视校正](features/rectify.md) | `Rectify` | 在同一 Operator 中按四角和宽高比重采样 |
| [重设画框](features/frame.md) | `FrameGesture` | 将屏幕矩形交给 `Frame`，合成选中的图片或序列 |
| [立体裁切](features/cutout.md) | `CutoutGesture` | 弹出形状菜单，选择本地 `Cutout` 或推理任务 `CutoutAI` |

脚本从[公开函数](api.md)进入同一功能。比如 `frame()` 收到的是原图像素范围，界面收到的是视图矩形，两者各自建立投影，再交给同一个合成函数。

## 完整版与 Lite

`tools/editions.py` 在打包时选定版本。两个 ZIP 内的入口同名，功能模块可以使用相同的相对导入。

| 包内文件及完整版源码 | Lite 源码 | 职责 |
| --- | --- | --- |
| `__init__.py` | `__init__.lite.py` | 注册 Blender 类型、挂接界面、导出 API |
| `api.py` | `api.lite.py` | 选择本版公开函数 |
| `runtime.py` | `runtime.lite.py` | 创建本版的 [BlendJob Runtime](runtime.md) |

两版共用本地功能、节点资产和公共函数。Lite 打包时按 `AI_PATHS` 排除 Server、模型设置和推理入口。完整版从 `ai_ui.py` 选用带 AI 功能的菜单、面板和立体裁切工具。

## 注册与设置

每个入口直接维护 `CLASSES`、`TOOLS` 和 `MENUS`。注册时先准备翻译和类型，再把设置挂到场景，最后接入工具、菜单、快捷键和回调。Runtime 最后注册、最先注销，其余项目按注册的逆序移除。

- **场景设置**随工程保存。`properties.py` 定义 `SettingsLite`，完整版在 `ai_ui.py` 扩展为 `Settings`。两版都通过 `Scene.anyimage_settings` 读取。
- **插件偏好**在工程间共用。`preferences.py` 提供 `addon_preferences()`，完整版在 `ai_preferences.py` 增加模型、设备和推理选项。

图像物体还带有自己的状态。生成网格时写入 `o_image_object` 标记，用于识别可以[烘焙](features/bake-mesh.md)的物体。烘焙成功后移除标记，撤销时随网格和修改器一起恢复。
