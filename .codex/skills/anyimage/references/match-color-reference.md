# Match Color Reference · 匹配参考图色彩

先[设置色彩参考](set-color-reference.md)，再对不同的图片调用 `anyimage.match_color_reference(target, color=0.5, lightness=0.0)`。任务保留透明度，返回调色后的原目标。

两个强度均为 0 到 1。先用默认值统一色调，明暗也需要靠近参考时再提高 `lightness`。

序列会将当前帧算出的映射用于整段。选一帧典型画面，再检查最亮和最暗的帧。
