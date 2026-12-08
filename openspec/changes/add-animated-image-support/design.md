## Context

历史提交 `e826850` 的 `common/image.py` 中，`extract_frame_range` 用 Offset 和 Frames 取源片段，`replace_empty_image` 负责恢复时间位置。`tests/anyimage/common/test_image_data.py` 明确覆盖了 97 帧素材、负偏移、片尾回移和单帧。这些行为可以独立恢复。

目前 `ImageEditTarget.capture` 同时锁定目标并读静态像素，`commit` 走单图打包。Remove Background 返回 alpha.npy，由 Blender 端乘回原 Alpha。Upscale 在后端完成 RGB 推理和 Alpha 缩放。Plane 从 `material_color_image` 得到独立静态图，再调用 `create_image_material` 和 `create_plane_object`。

## Goals / Non-Goals

首期沿用现有入口和 Image User 设置，允许去背景、放大、转平面连续使用。AI 处理整幅 SDR 帧，按 Blender 帧序逐帧对应。暂不支持关键帧或驱动控制的取帧参数、变速重采样、音频输出、时序模型和浮点动图推理。其他工具保留原有输入限制。

## Decisions

### 分开处理时间线位置和媒体编号

从实际使用者读取 Start、Offset、Frames、Cyclic 和 Auto Refresh。场景当前帧、预览范围和渲染范围均不参与。设可用源跨度为 N，N 必须大于零。Frames 为正时取 K = min(Frames, N)，否则取 N。视频从 1 编号。序列以文件名实际数字为帧号，按同目录、前缀、扩展名和编号格式定位，使用最小至最大编号的跨度。令首编号为 B，起点为 clamp(1 + Offset, B, B + N − K)，读取连续 K 帧。仅检查所需区间的缺号，避免排序后悄悄跳帧。非 1 起号时用 Blender 实际解析路径做对照，避免重复加起始编号。

| 输入 | 读取 | 结果 Start / Offset / Frames |
| --- | --- | --- |
| 97 帧视频，Start 4，Offset 70，Frames 24 | 71–94 | 4 / 70 / 24 |
| 同上，Offset 90 | 74–97 | 4 / 73 / 24 |
| 同上，Offset −5 | 1–24 | 4 / 0 / 24 |
| 文件 1001–1050，Start 20，Offset 1005，Frames 3 | 1006–1008 | 20 / 1005 / 3 |

保留旧版片尾回移意味着越界时会包含更早的帧。Cyclic 只决定结果如何播放。输出首编号为实际提取的素材首帧号，Offset 为首编号减一。编号至少四位，按尾帧统一补零，替换时按当前场景帧同步 Image User 的当前帧，开启自动刷新，开启 Cyclic。即使 K 为 1 也按序列交付。

### 一个操作对应一个 Job

从 capture 拆出目标绑定逻辑，保留静态像素读取供原调用者使用。仅两个 AI 操作扩展 poll 和菜单判定。复用绑定校验、对象材质隔离和撤销。请求用普通字典传编号序列路径、首帧和数量、尺寸及现有模型参数。播放快照留在主线程。

完整版和 Lite 共用 `common/animation.py` 的帧范围计算和视频解码。Blender 在独立 Image 上用同尺寸的 `Image.scale(frame=...)` 选取指定帧，从像素缓冲读取 RGBA，逐帧释放缓冲并导出临时 PNG。此调用会标记图像为已修改，因此始终使用独立 Image。每次 Modal 定时事件处理一帧，在 Blender 底部状态栏显示进度条，支持 Esc 取消。准备完成后移除临时 Image，任务结束后清理输入目录。

原有编号序列直接使用选定的文件范围。Server 对两类来源接收相同的编号序列参数，一次 Job 顺序读取全部选定帧并返回一个结果序列。视频解码由 Blender 提供。AI 输入限定为普通外部 SDR sRGB 素材。

两个 Job 各自循环，复用模型会话和各自单帧推理函数。去背景只在模型输入副本上清零透明 RGB，保存直通 RGB 和原 Alpha × 模型遮罩。放大复用现有尺寸限制、分块推理和 Alpha 缩放。后端每帧检查取消、报告进度，顺序写入单个 NPY。去背景返回 float32 遮罩 `alpha.npy`，形状为 (N,H,W)。放大返回 uint8 RGBA `upscale.npy`，形状为 (N,2H,2W,4)。Blender 内存映射读取每一帧，去背景时合成原图与遮罩，按业务名输出 PNG。静态图使用相同的 NPY 文件名，省略帧维度。HDR 放大保留 float32 精度。

### 外部序列的所有权

视频和序列使用外部文件引用。提交任务时确定输出位置，Blender 在收到 NPY 后写入目标目录。

- 已保存工程使用 `//AnyImage/<源名>-<操作>-<唯一标识>/`，以相对路径引用。目录不可写时报告错误。
- 未保存工程在动图预处理和任务提交前提示先保存工程。

响应时核对 NPY 形状、类型、绑定、源路径及播放快照。提交时使用 has_other_image_user 判断引用，独占时原位更新 Image，共享时创建独立 SEQUENCE，设置播放和透明显示。失败时恢复原绑定和播放设置，停止写入后仅清理本次未提交的帧。撤销和重做保留文件。清理 Job 文件时保留已交付序列。

### Plane 只转移播放设置

动图走独立 Image 数据块并引用同一外部文件，保留 source 和路径。复用现有材质创建和几何流程，在创建对象前直接向 Color 纹理的 image_user 写回 Start、Offset、Frames、Cyclic，启用自动刷新。这里没有裁掉源帧，所以保留 Offset。材质适配只作用于独立副本。失败释放副本和材质。无需 AI、解码器或新节点组。

### 后续功能的复用边界

Match Color 可复用取帧和序列提交，在任务开始固定参考图。Depth Plane 可复用同一帧区间，颜色与深度按序号配对，另行验证几何节点能否逐帧采样。Cutout 需要先决定固定裁切区域还是跟踪主体，以及拓扑是否变化。当前仅共享取帧、播放设置与文件生命周期，单帧算法和几何策略留在各功能内。

## Risks / Trade-offs

逐帧蒙版可能闪烁。长视频占用磁盘，放大后像素量约为四倍。首期用可取消的顺序处理控制内存，并在磁盘不足时报告失败帧。视频需要先写入临时 PNG，开始推理前有准备时间，临时磁盘用量随选定帧数增长。
