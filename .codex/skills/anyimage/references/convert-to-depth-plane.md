# Convert to Depth Plane · 透视凹凸面

风景或室内照片需要小幅移镜时，用 `anyimage.convert_to_depth_plane(source)`。它从当前帧估计深度，返回保留原图透视的网格。

先对齐原视角，再移到镜头运动的两个端点。Depth Scale 从 1 起，重点看前景边缘是否拉长。遮挡处露出大片缺口时，拆出前景并补全背景。
