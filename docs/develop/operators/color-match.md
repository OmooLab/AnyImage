# 色彩匹配

`features/color_match/operators.py` 中的 `SetColorReference` 和 `anyimage.set_color_reference(target)` 同步设置场景参考图。视频和序列通过 `current_frame()` 读取当前帧，打包为静态参考图。`properties.py` 同步参考画廊和色板，功能包内的 `reference.py` 准备并缓存参考图数据。

`matching.py` 对参考图按 Alpha 加权采样，对目标图均匀采样，每张图最多取 16,384 个像素。两者共用 `palette.py` 的 NumPy 取色流程。

1. 彩色样本先用 Wu 算法划分颜色，再在 CIE Lab 中用加权 K-means 得到最多 128 个候选色。各平台使用相同的初始分组序列。灰度样本直接统计各灰阶的像素数。
2. 按邻近色相的占比和 CAM16 彩度评分，逐步放宽色相间隔，选出最多四种代表色。
3. 将候选色的像素数计入 OKLab 中最近的代表色。合并近似色时保留占比最大的颜色，合计占比作为面积权重。

`MatchColorReference` 按两张色板的面积权重计算最小代价匹配，用单调三次插值连接亮度分位点，超出区间时沿用端点的亮度偏移。

拖动鼠标时，目标对象或纹理节点显示当前帧的降采样预览。对象与其他物体共用材质时，预览使用独立材质。

取消会恢复原图。确认时先恢复原绑定，校验目标和参考图，再用预览的映射处理全分辨率 RGB，保留 Alpha。静态结果通过 `ImageEditTarget.commit()` 提交。序列由 `MatchColorSequence` 逐帧应用同一映射和强度，通过 `common/animation.py` 的 `save_frames()` 写出并提交。

`anyimage.match_color_reference(target)` 返回 Job。静图直接完成，序列按当前帧计算一次映射后逐帧应用。视频需先提取帧。
