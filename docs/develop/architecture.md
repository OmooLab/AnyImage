# 程序架构

| 模块 | 职责 |
| --- | --- |
| `__init_lite__.py`、`__init__.py` | Lite 版与完整版的类型、工具、菜单、快捷键注册，以及各自的 Runtime 生命周期 |
| `menus.py`、`panels.py` | Lite 菜单、无缝组菜单与公共面板 |
| `preferences.py`、`ai_preferences.py` | 公共工具设置、AI 设置、设备与模型枚举及读取入口 |
| `properties.py` | 基础 Scene 属性、手势与参考状态、参考生命周期和 Operator 属性构造 |
| `tools.py` | 3D View WorkspaceTool 声明 |
| `ai_ui.py` | 完整版菜单、服务器面板、场景设置与立体裁切工具 |
| `keymaps.py` | 扩展快捷键的注册与清理 |
| `common/` | Blender 侧公共能力 |
| `operators/` | 交互、任务参数、结果导入和 Undo |
| `server/` | 独立环境内的媒体处理、推理和产物写出 |

## 注册与配置

`__init_lite__.py` 与 `__init__.py` 分别直接导入本版的类型，在各自的 `CLASSES` 中按设置、Operator、Menu、Panel 逐项列出，并各自直接遍历静态清单注册，注销时反序遍历同一清单。`CompositeFrame` 在调用它的 `FrameImages` 之前注册。完整版从公共与 AI 翻译目录组合译文。

顶层入口注册类型后，通过 `tools.py` 组织 WorkspaceTool，通过 `keymaps.py` 注册快捷键。注销时关闭 Runtime、清理参考资源、快捷键、菜单、Scene 属性和工具，最后按 `CLASSES` 逆序注销类型。公共设置与 AI 设置分别在 `preferences.py`、`ai_preferences.py` 定义，均通过 `addon_preferences()` 读取。基础文件只依赖基础能力，AI 文件在其上扩展。

**处理分辨率上限** 限制模型分析输入和**2倍高清**可提交源图的长边。**画框分辨率上限** 限制**重设画框**输出长边。**最小相对边长** 与 **边界扩展** 控制**立体裁切**的网格密度和轮廓边界采样。

## 执行边界

```mermaid
flowchart TD
    A[主线程进入 JobOperator.run] --> B[读取目标和输入]
    B --> C{需要 Server？}
    C -->|是| D[通过 self.call 提交参数]
    D --> E[Server 处理媒体并写入任务目录]
    E --> F[主线程读取结果]
    C -->|否| G[本地逐帧处理并上报进度]
    F --> H[提交 Blender 数据与 Undo]
    G --> H
```

**提取帧**、**面片**、**重设画框**、**局部显隐**、**透视校正**、**色彩匹配**、**烘焙网格**和无需推理的**立体裁切**在 Blender 内执行。Server 的 `jobs.py` 处理去背景和放大，`models/` 负责模型适配，`geometry/` 处理深度、法线和全景任务。Server 模块通过内部相对导入共享能力，Blender 侧通过 `common/` 复用。

MoGe-2 与 MoGe-3 共用几何后处理，返回包含深度、三维坐标、法线、遮罩和相机内参的预测字典。深度平面和全景分别从预测结果中读取所需数据。参见 [Runtime](runtime.md) 与 [产物协议](outputs.md)。

## 对象与模型状态

Any Image 创建的图片 Mesh 通过 `o_image_object` 提供对象图片操作。Bake 成功后固化网格并移除该标记，结果成为普通 Mesh。Undo 恢复原节点栈和能力。Shader Editor 的贴图节点继续按活动编辑树解析目标。

`runtime.py` 的 `ai_status()` 汇总模型安装状态和 Runtime 快照，同一次 UI 绘制复用一份状态。模型枚举与档位来自静态目录。服务端在创建 Session 前校验文件内容，并以模型 key 发布状态。流程见 [Runtime](runtime.md)。
