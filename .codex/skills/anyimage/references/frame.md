# Frame · 裁框与合图

裁出矩形区域用 `anyimage.frame(source, (left, top, right, bottom))`。省略边界取整图。边界可以向外扩展，须与源图重叠。

合图前摆好各张 Image Empty，再用 `anyimage.frame(source, layers=[layer])`。图层按场景位置正交投到源图平面。成功后返回更新的 `source`，并移除传入的额外图层物体。要保留分层就先复制。

静态主图只取各图层当前帧。要输出动画，先[抽帧](extract-frames.md)，让主序列决定播放范围。
