# Blender 公共能力

`src/anyimage/common/` 存放多个功能共用的代码。按职责从对应模块导入。

| 模块 | 职责 |
| --- | --- |
| `image.py`、`image_target.py` | 图像读写、目标解析、共享引用和 Undo |
| `animation.py` | 视频解码、帧区间、序列输出与播放设置 |
| `ai.py`、`image_input.py` | 模型检查、任务参数和推理输入 |
| `color_image.py`、`color_space.py`、`hdr_image.py` | 材质颜色、亮度阈值、色彩转换与 HDR |
| `sampling.py`、`projective_image.py` | 分块双线性采样、透视变换与预乘 Alpha 插值 |
| `selection.py`、`polygon.py` | 选区路径、画笔轮廓、栅格化与预览网格 |
| `viewport.py`、`image_gesture.py`、`image_preview.py`、`tool_status.py` | 视图投影、手势、GPU 预览与状态栏提示 |
| `conversion.py`、`panorama.py` | 源对象校验与替换、面片创建、全景裁剪与 World 创建 |
| `depth_geometry.py` | 加载深度和法线、计算尺度、拟合深度方向 |
| `material.py`、`node.py`、`bake.py` | 创建图像材质、加载节点组、设置修改器输入与隔离烘焙场景 |

## 图像生命周期

`image_rgba()` 读取从上到下排列的 RGBA，`create_image_edit_result()` 写回时转换为 Blender 的行序。`image_pixels()` 保留原始行序，供内容快照和恢复使用。投影插值使用预乘 Alpha，读取打包的字节图像时可从原始数据恢复透明处的 RGB。

- 解析目标时，界面调用 `image_edit_owner(context)`，脚本用 `explicit_image_owner(source)` 校验传入的对象或贴图节点。对带材质的对象，`object_image_texture()` 从当前渲染器的材质输出追踪相连的颜色贴图。
- `ImageEditTarget.bind(context)` 和 `ImageEditTarget.from_source(source)` 分别绑定界面和脚本目标。写回前检查对象、材质、节点和 Image 是否仍匹配。同一静态图目标的排队任务会跟随前一任务成功替换的图像。
- `replace_image()` 对独占的 Image 原地更新内容。共享图像时为当前目标分配独立 Image。以对象为目标时，`ImageEditTarget.commit()` 还会隔离共享材质。直接编辑节点则影响该节点的所有用户。
- `prepare_image_undo()` 在覆盖未保存的像素前记录原始状态。需要手动记录撤销的操作在成功后调用 `push_edit_undo()`。

动图用 `current_frame()` 读取当前帧，或通过 `animation_source()` 保存工程路径、媒体路径、帧区间和播放设置。提取帧、移除背景、2倍高清和色彩匹配共用 `save_frames()`，逐帧写出、上报进度，并在提交前复核绑定和播放设置。目录和文件格式见 [Job 产物](outputs.md)。

## 推理输入

`prepare_ai_input()` 将静态图像或选区写为 RGBA 快照。字节输入通常用 `uint8`，缩放结果用 `float32`。缩放时 RGB 用 Lanczos3，Alpha 独立采样，全景用 Box，其他输入用最近邻。

`edit_inputs()` 为**移除背景**和**2倍高清**准备输入。8 位序列直接传入帧路径，静态图和浮点序列使用临时 NPY，在写回完成后释放。HDR 识别按线性亮度压缩高光再编码为 sRGB，HDR 放大则记录原始颜色范围，在放大后还原。

## 手势与选区

`ImageGesture` 记录屏幕路径，提交时投影到图片空间。脚本直接提供图片像素坐标。两条路径共用 `SelectionPath` 和局部栅格化，生成带范围与覆盖值的 `SelectionMask`，用于局部显隐或立体裁切。

简单多边形预览由 `mathutils.geometry.tessellate_polygon()` 三角化，自交轮廓按非零环绕规则填充。画笔预览与提交共用 `brush_footprint_polygons()` 生成的圆形印记和连接条。

## 颜色、材质与节点

8 位图像按场景 View Transform 选择 OCIO 逆变换，在场景线性空间与 sRGB 解码结果混合。**Color Compensation** 默认 0.3。补偿结果写为 16 位浮点 EXR。关闭补偿或缺少逆变换时，普通贴图可保存为 sRGB PNG，要求线性输出的面片仍写 EXR。

`material_highlight_threshold()` 用完整源图的亮度分布和空间对比估计高光阈值。普通图比较四角和中心，全景比较下方和上方区域。统计保留透明区域的 RGB，无有效像素、数据非有限或亮度一致时返回 1。

`create_image_material()` 连接颜色、Alpha 和法线。`load_node_group()` 从 `src/anyimage/assets/O_AnyImage.blend` 按名称加载资产，`set_modifier_input()` 写入修改器参数。构建与验证见[节点资产](node-assets.md)。

[色彩匹配](operators/color-match.md)的参考缓存、色板和匹配算法分别位于 `features/color_match/` 下的 `reference.py`、`palette.py` 和 `matching.py`。场景切换参考时释放无引用的缓存，重新加载工程、撤销或重做时清空缓存。
