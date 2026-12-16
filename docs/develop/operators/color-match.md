# 色彩匹配

`SetColorReference` 将选中对象或着色器纹理节点的图片设为当前场景的参考图。视频和序列通过 `current_frame()` 读取当前帧，再打包为静态参考图。`properties.py` 同步参考画廊和色板，`common/color_reference.py` 准备参考图的颜色数据。

`MatchColorReference` 将线性 Rec.709 像素转换到 Oklab。`common/color_match.py` 按色板中各颜色的占比计算最小代价匹配，用单调三次插值连接亮度分位点，超出区间时沿用端点的亮度偏移。

拖动鼠标时，目标对象或纹理节点显示当前帧的降采样预览。对象与其他物体共用材质时，预览使用独立材质。

取消会恢复原图。确认时先恢复原绑定，校验目标和参考图，再用预览的映射处理全分辨率 RGB，保留 Alpha。静态结果通过 `ImageEditTarget.commit()` 提交。序列由 `MatchColorSequence` 逐帧应用同一映射和强度，通过 `animation.save_frames()` 写出并提交，支持撤销。
