# Operator 实现索引

## Convert To 与 Cutout 的图像流程

面片可转换整个动画片段。其余转换和裁切工具取当前帧，再确定使用原图的哪一块。需要深度或法线时，将所选区域交给 MoGe。材质和 World 的颜色始终取自原图的同一区域，静态结果按颜色处理方式打包为 PNG 或 EXR。

```mermaid
flowchart TD
    source["确定原图范围"] --> ai{"需要深度或法线？"}
    ai -->|否| color["从原图同一区域创建颜色贴图"]
    ai -->|是| input["提交所选区域给 MoGe"]
    input --> geometry["收到深度或法线"]
    geometry --> color
    color --> result["创建物体或 World"]
```

| 工具 | 使用哪块原图 | AI 提供什么 | 结果 |
| --- | --- | --- | --- |
| Plane | 静态图、视频或序列的整帧 | 无 | 矩形面片，动图使用线性 EXR 颜色序列 |
| Depth Plane | 整图 | 深度、对象空间法线 | 随透视起伏的表面 |
| Relief | 整图 | 深度、切线空间法线 | 浮雕 |
| World | 最大居中 2:1 区域 | 无 | 世界环境 |
| Panorama | 最大居中 2:1 区域 | 深度、法线及烘焙权重 | 全景物体与 World，共用一张颜色贴图 |
| Cutout | 选区外接矩形，选区与源 Alpha 决定轮廓 | 面片与体块可选法线，深度形状需要深度与法线 | 沿轮廓生成的网格 |

## 源码索引

| 源码（相对 `src/anyimage/`） | 功能 |
| --- | --- |
| `operators/ai_setup.py` | [AI 环境管理](ai-setup.md) |
| `operators/clipboard_image/` | [剪贴板图片](clipboard-image.md) |
| `operators/convert_to_plane.py`、`operators/depth_plane.py` | [**转为面片**、**转为凹凸面**与**转为浮雕**](convert-to-plane.md) |
| `operators/convert_to_panorama.py` | [**转为立体全景**](convert-to-panorama.md) |
| `operators/cutout_tool/` | [**立体裁切**](cutout-tool.md) |
| `operators/extract_frames.py`、`operators/clean_sequences.py` | [提取帧与序列输出](../outputs.md)、[清理未使用的序列](job-files.md) |
| `operators/frame_tool/operators.py` | [**重设画框**](frame.md) |
| `operators/mask_tool.py` | [**局部显隐** Alpha 编辑](mask.md) |
| `operators/rectify_tool.py` | [**透视校正**](rectify.md) |
| `operators/remove_background.py` | [**移除背景**](remove-background.md) |
| `operators/color_match.py` | [**色彩匹配**](color-match.md) |
| `operators/bake_mesh/operators.py` | [**烘焙网格**](bake-mesh.md) |
| BlendJob 内置 Operator | [Job 文件清理](job-files.md) |
| `operators/upscale.py` | [**2倍高清**](upscale.md) |

单文件功能按业务命名；复杂功能包在 `operators.py` 定义 Operator 和入口协调逻辑，其余模块承载具体实现。包的 `__init__.py` 导出实际使用的类型；扩展的 `__init__.py` 与 `__init_lite__.py` 分别直接导入并在 `CLASSES` 中逐项列出本版的注册类型。交互式工具在 `tools.py` 和 `ai_ui.py` 中定义，由各版本入口注册。本地与 AI 任务的写法见 [BlendJob 与 Server](../runtime.md)。
