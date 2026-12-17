# Job 产物

Server 将结果写入任务目录，在返回字典中记录相对文件名和元数据。Blender 主线程通过 `JobResult.file(key)` 获取文件路径，从 `JobResult.value` 读取数据。需要长期保留的静态贴图打包到工程中，序列写入工程旁的 `AnyImage/` 目录。

## 图像处理

| Server 函数 | 文件 | 内容和消费方式 |
| --- | --- | --- |
| `remove_background` | `alpha.npy` | 静态图和 EXR 序列使用 float32 遮罩，形状为 N×H×W，Blender 用它更新原图 Alpha |
| `remove_background` | `rgba.npy` | 8 位序列由 Server 合成 Alpha，返回 N×H×W×4 的 uint8 RGBA |
| `upscale_image` | `upscale.npy` | N×2H×2W×4 的 RGBA，SDR 用 uint8，HDR 用 float32 |

N 为帧数，静态图取 1。H 和 W 为输入高度和宽度。HDR 去背景保留原图的浮点颜色，放大时单独缩放原始 Alpha。输入快照和目标绑定见[图像生命周期](common.md#图像生命周期)。

## 工程序列

`common/animation.py` 的 `sequence_output()` 为每次输出创建独立目录。提取帧使用 `//AnyImage/<素材名>/`，移除背景、2倍高清、色彩匹配、面片转换和重设画框分别添加 `_removebg`、`_upscale`、`_match`、`_plane` 和 `_frame` 后缀。重名时依次添加 `.001`、`.002`。

帧文件按实际素材帧号命名，如 `frame.0021.png` 或 `frame.0021.exr`。Start 沿用原值，Offset 为首文件编号减一，结果开启循环和自动刷新。写入期间以 `.writing` 标记未完成的目录，成功后移除标记，失败或取消时清理本次输出。

`features/sequences.py` 根据当前工程的 `bpy.utils.blend_paths(absolute=True)` 查找未引用的序列目录。删除前重新核对引用、文件和大小。**撤销历史、备份和同目录的其他工程仍可能依赖这些文件。** 详见[序列清理与 Job 文件清理](operators/job-files.md)。

## 深度与法线

| Server 函数 | 输出 |
| --- | --- |
| `generate_depth_plane_geometry` | `depth.exr`、相机内参、凹凸面的对象空间法线或浮雕的切线空间法线 |
| `generate_cutout_artifacts` | `object-normal.png`，深度形态另有 `depth.exr` 和相机内参 |
| `generate_panorama_geometry` | `depth.exr`、带烘焙权重的 `object-normal.png` |

MoGe 用 RGB 推理，透视深度和法线共用一次预测。仅需法线时调用 `infer_normal()`。`depth` 指向 float32 EXR，RGB 保存相机空间 XYZ，Alpha 保存源 Alpha 与模型有效性的乘积。`intrinsics` 是按预测尺寸换算的 3×3 像素内参。

`common/depth_geometry.py` 读取 Alpha 大于 0.95 的有限正深度。参考深度取不超过样本中位数 1.1 倍的近景样本的第 95 百分位，无可用样本时取 8。深度贴图按 Non-Color 和 `CHANNEL_PACKED` 加载。

`object_normal` 对应 `object-normal.png`，`tangent_normal` 对应 `tangent-normal.png`。两者按 Non-Color 加载。烘焙网格时按最终网格和 UV 烘焙切线空间法线。

**立体全景**的 EXR 用 RGB 保存径向距离，Alpha 保存源 Alpha 与融合有效性的乘积。法线 PNG 的 Alpha 保存烘焙权重。Blender 将烘焙出的地形法线与天空的球面法线合成 RGB 贴图。

`common/color_image.py` 独立准备材质贴图，保留原图或裁切范围的分辨率。立体裁切基于选区包围盒内的原始 RGBA 创建材质，结合源 Alpha 和选区覆盖值生成网格。
