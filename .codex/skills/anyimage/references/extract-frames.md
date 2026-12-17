# Extract Frames · 提取视频帧

要逐帧去底、放大或调色时，先保存工程，确认外部视频的播放范围。Start 决定时间线位置，Offset 跳过素材开头的帧，Frames 决定处理长度。

`anyimage.extract_frames(target)` 将选段写成 PNG 序列，原位替换视频并返回原目标。核对首尾帧和时间线位置。

序列保存在工程旁的 `AnyImage/` 目录，移动工程时一起带走。
