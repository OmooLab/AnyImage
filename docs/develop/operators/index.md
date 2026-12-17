# Operator 实现索引

界面 Operator 从 Blender 上下文获取目标，[Python API](../api.md) 接受显式参数。两者共用 `features/` 下的功能实现。简单功能用单文件，复杂功能包以 `operators.py` 为入口。

## 转换与立体裁切

普通面片可以逐帧转换序列，视频先提取帧。其余转换与立体裁切读取当前帧。材质和 World 的颜色取自原图，MoGe 负责估计几何信息。

| 工具 | 使用哪块原图 | AI 提供什么 | 结果 |
| --- | --- | --- | --- |
| Plane | 静态图或序列的整帧 | 无 | 矩形面片，序列使用线性 EXR 贴图 |
| Depth Plane | 整图 | 深度、对象空间法线 | 随透视起伏的表面 |
| Relief | 整图 | 深度、切线空间法线 | 浮雕 |
| World | 最大居中 2:1 区域 | 无 | 世界环境 |
| Panorama | 最大居中 2:1 区域 | 深度、法线及烘焙权重 | 全景物体与 World，共用一张颜色贴图 |
| Cutout | 整帧或选区外接矩形，选区与源 Alpha 决定轮廓 | 面片与体块可选法线，深度形状需要深度与法线 | 沿轮廓生成的网格 |

## 源码索引

| 源码（相对 `src/anyimage/features/`） | 功能 |
| --- | --- |
| `clipboard/` | [剪贴板图片](clipboard-image.md) |
| `sequences.py` | [提取帧与序列输出](../outputs.md)、[清理未使用的序列](job-files.md) |
| `frame/` | [重设画框](frame.md) |
| `mask.py` | [局部显隐](mask.md) |
| `rectify.py` | [透视校正](rectify.md) |
| `color_match/` | [色彩匹配](color-match.md) |
| `remove_background.py` | [移除背景](remove-background.md) |
| `upscale.py` | [2倍高清](upscale.md) |
| `plane.py`、`depth_plane.py` | [转为面片、凹凸面与浮雕](convert-to-plane.md) |
| `world.py`、`panorama.py` | [转为世界环境与立体全景](convert-to-panorama.md) |
| `cutout/` | [立体裁切](cutout-tool.md) |
| `bake_mesh/` | [烘焙网格](bake-mesh.md) |
| `seamless.py` | 新建融合组、设置融合组成员 |
| `ai_setup.py` | [AI 环境管理](ai-setup.md) |
| BlendJob 内置 Operator | [Job 文件清理](job-files.md) |

交互工具由 `tools.py` 和 `ai_ui.py` 定义。完整版和 Lite 分别在 `__init__.py`、`__init__.lite.py` 注册各自的类型。任务执行方式见 [BlendJob 与 Server](../runtime.md)。
