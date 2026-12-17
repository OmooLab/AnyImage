# Convert to Plane · 整图面片

做背景、屏幕或矩形贴片时，用 `anyimage.convert_to_plane(source)` 得到带材质的矩形网格。需要薄板时调 Thickness。想让网格边缘贴合主体轮廓，选 [Cutout](cutout.md)。

面片可以保留动画。保存工程后，视频先[抽帧](extract-frames.md)，已有序列可直接转换。播放范围会写为线性 EXR 序列，检查起始帧和时长。要继续播放就保留面片，烘焙只留当前帧。
