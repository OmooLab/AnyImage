---
name: anyimage
description: 在 Blender 中用 Any Image 制作天空与环境光、立体全景环境、远景布景、动态面片或单体模型。适合根据文字、参考图或图像序列制作这些场景元素。
---

# Any Image

按用户需要的结果选任务。复杂场景可以组合多项，简单结构直接用 Blender 建模。

| 任务 | 适用场景 |
| --- | --- |
| [制作天空与环境光](references/sky.md) | 天空、环境照明和反射 |
| [制作立体全景环境](references/panorama.md) | 需要连续地面和周围地形的洞穴、山谷、庭院 |
| [制作远景布景](references/backdrop.md) | 窗外城市、层叠远山，按镜头视差选择面片或凹凸面 |
| [制作动态面片](references/animated-plane.md) | 用图像序列表现烟雾、雨幕、火焰 |
| [制作单体模型](references/object.md) | 从图中提取能独立编辑的物体或部件 |

## 动手前

保留原图，按用户要求做到指定阶段。已有工程沿用原设置，按用户指定的范围修改。新工程默认用 **EEVEE**，生成贴图前设好颜色管理。

| 启动设置 | Blender 4.5 | Blender 5.2 |
| --- | --- | --- |
| `render.engine` | `BLENDER_EEVEE_NEXT` | `BLENDER_EEVEE` |
| `view_settings.view_transform` | `AgX` | `ACES 2.0` |

两版都用 Look `None`、曝光 0、Gamma 1、渲染 64 采样、视口 16 采样，开启光线追踪、运动模糊、景深抖动和视口阴影抖动。默认 1024 × 1024，30 fps。还原画面时按原图宽高比取景。

交付工程前，重新打开文件确认贴图可读。附上主机位预览，说明推测补全的部位和可用视角。

## Python API

首次调用先看[导入与输入](references/api.md#导入与输入)和[返回值与串行执行](references/api.md#返回值与串行执行)。参数和示例按函数名查 [API 参考](references/api.md)。
