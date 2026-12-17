# 提取帧

`features/sequences.py` 的 `extract_frames()` 将视频播放范围内的帧写成 PNG 序列，写完后把原物体或纹理节点切换到新序列。后续的移除背景、色彩匹配等操作可以逐帧读取这组文件。

## 素材帧号与场景帧号

场景的 Start 决定从哪一帧开始播放。素材的 Offset 和 Frames 决定读哪一段视频。`common/animation.py` 的 `frame_range()` 优先保留请求的长度，尾部帧数不足时向前移动起点。

例如，视频总长 100 帧，Start 为 50，Offset 为 90，Frames 为 20。从第 91 帧开始只剩 10 帧，因此实际提取第 81 到 100 帧。输出文件从 `frame.0081.png` 开始，Offset 调整为 80，仍从场景第 50 帧开始播放。

## 解码与提交

`movie_frames()` 为解码单独加载一份临时 Image。调用 `Image.scale(width, height, frame=number)` 时保持原尺寸，借此选中指定帧的缓冲区。Blender 会把这份 Image 标为已修改，因此解码使用独立副本。每帧读完就释放缓冲区。

`save_frames()` 写入前后都会核对目标绑定、工程路径、素材路径和播放设置。核对通过后才替换图像引用。中途取消或失败时，`sequence_output()` 清理本次写出的文件。目录和命名规则见 [Job 产物](../outputs.md)中的「工程序列」。
