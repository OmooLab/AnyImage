# Job 产物

Server 将结果写入 Job 目录，在结果字典中返回相对文件名和任务数据。Blender 主线程通过 JobResult 读取文件，创建或更新 Image、Mesh、Material 和 Object。

| Server 函数 | 文件 | 消费方 |
| --- | --- | --- |
| `remove_background` | `alpha.npy` | 静态图和 EXR 序列由 Blender 将 float32 遮罩乘入原 Alpha，形状为 N×H×W |
| `remove_background` | `rgba.npy` | 8 位序列由 Server 合成 Alpha，Blender 逐帧写出 PNG。数组为 uint8 RGBA，形状为 N×H×W×4 |
| `upscale_image` | `upscale.npy` | 数组形状为 N×H×W×4。SDR 使用 uint8 RGBA，HDR 使用 float32 RGBA |
| `generate_depth_plane_geometry` | `depth.exr` 和法线贴图 | Depth / **浮雕** |
| `generate_cutout_artifacts` | `object-normal.png`，深度预设另有 `depth.exr` | **立体裁切** |
| `generate_panorama_geometry` | `depth.exr`、`object-normal.png` | **立体全景** |

N 为实际处理帧数，静态图取 1。动图结果按素材帧号命名，例如 `frame.0021.png`。提取帧写入工程旁的 `AnyImage/<素材名>/`，去背景、高清化、色彩匹配、面片转换和重设画框分别使用 `_removebg`、`_upscale`、`_match`、`_plane` 和 `_frame` 目录后缀。Start 沿用原值，Offset 为首文件编号减一，结果开启循环与自动刷新。

`common/animation.py` 的 `sequence_output()` 为每次输出新建目录，重名时依次添加 `.001`、`.002`。旧目录保留供 Undo 和 Redo 使用。写入失败或取消时清理本次未完成的输出。成功后，`.anyimage` 保存工程和序列文件清单。

`CleanUnusedSequences` 只清理属于当前工程、清单匹配且未被引用的往次会话输出。当前会话生成的序列受保护。用户确认时再次核对清单和使用情况，详情见[序列清理与 Job 文件清理](operators/job-files.md)。

## 深度与法线协议

| 返回字段 | 内容 |
| --- | --- |
| `depth` | float32 EXR，透视产物 RGB 保存相机空间 XYZ，Alpha 保存源 Alpha × 模型有效性 |
| `intrinsics` | 透视深度任务在结果字典中返回的 3×3 相机内参 |
| `tangent_normal` | `tangent-normal.png`，切线空间法线 |
| `object_normal` | `object-normal.png`，对象空间法线 |

| 功能 | 法线空间 |
| --- | --- |
| 普通面片、未请求 AI 法线的裁切 | 网格法线与颜色 Bump |
| 各种带 AI 法线的裁切、凹凸面、立体全景 | Object Space |
| 浮雕 | 按平面编码的 Tangent Space |
| Bake Mesh 生成的法线贴图 | 根据最终网格与 UV 烘焙的 Tangent Space |

```mermaid
flowchart TD
    A[源 RGB 与 Alpha] --> B[限尺寸 RGB 推理]
    B --> C[MoGe 预测结果]
    C --> D[写出深度与法线]
    A --> E[源 Alpha 写入有效通道]
    E --> D
    D --> F[Blender 加载并 Pack]
```

参考深度由 `common/depth_geometry.py` 从产物计算：先按 Alpha 阈值和有限正深度筛选样本，剔除超过样本中位数 1.1 倍的远处背景，再取 95 分位数；无可用样本时返回基准值。加载后设置 Non-Color 和 CHANNEL_PACKED。**凹凸面**使用对象空间法线，**浮雕**使用切线空间法线，法线 PNG 均以 Non-Color 加载。

**立体全景**的 EXR RGB 保存径向距离，Alpha 保存源 Alpha 与融合有效性的乘积。全景法线 PNG 的 Alpha 保存烘焙权重。Blender 用该权重烘焙地形法线，再与天空的球面法线合成一张 RGB 贴图。

## 颜色与图像编辑

`common/color_image.py` 为**面片**、**立体全景**和**立体裁切**准备独立的材质颜色，MoGe 的输入取自 Blender 当前像素，见[图像生命周期](common.md#图像生命周期)。**立体裁切**使用 Selection bounds 内的源图；网格创建时组合源 Alpha 与 SelectionMask。颜色分辨率与分析尺寸分别处理。

`ImageEditTarget` 统一 Image Empty 和 Shader Image Texture 的编辑目标及共享引用。HDR 去背景通过 `BackgroundInput` 保留 Blender 浮点 RGB，并应用 Server 返回的连续 Alpha。
