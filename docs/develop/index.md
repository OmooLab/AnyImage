# 开发文档总览

Any Image 在 Blender 中编辑图片、生成网格和材质。源码位于 `src/anyimage/`。从[功能索引](features/index.md)可以按工具名称找到实现文件。

## 从一张图片到可编辑网格

以去掉背景、沿轮廓建模、再烘焙为例。三个操作处理同一张图，写回场景的方式各不相同。

| 阶段 | 场景中发生的变化 | 实现位置 |
| --- | --- | --- |
| [移除背景](features/remove-bg.md) | 原来的 Image Empty 显示去背后的图片 | `features/remove_bg.py` |
| [立体裁切](features/cutout.md) | 保留 Image Empty，另建带材质和几何节点的网格 | `features/cutout/object.py` |
| [烘焙网格](features/bake-mesh.md) | 保留原物体，将修改器结果写入网格和贴图，移除已烘焙的修改器 | `features/bake_mesh/` |

其中，物体和图片的引用关系由 Blender 管理。Server 根据输入文件返回遮罩、深度图或法线贴图，几何节点在 Blender 中生成最终形状。

## 按职责查阅

- [程序架构](architecture.md)和 [Python API](api.md) 说明界面与脚本在哪一步共用实现，以及完整版和 Lite 各自导出什么。
- [Blender 公共能力](common.md) 说明图像的持有者、像素坐标、序列和色彩空间。
- [BlendJob 与 Server](runtime.md) 追踪一次推理任务。[Job 产物](outputs.md) 对照任务文件、数组形状和工程实际引用的文件。
- [节点资产](node-assets.md) 对照节点组名称、Python 源码和跨节点传递的属性。
- [开发与发布](development.md) 列出本地测试、打包校验和发布步骤。
