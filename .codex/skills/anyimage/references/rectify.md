# Rectify · 透视校正

把斜拍的门窗、招牌或包装正面拉正做贴图。沿同一平面取四个角，顺序不限。

`anyimage.rectify(source, points)` 自动估计宽高比。已知实物尺寸时用 `anyimage.rectify(source, points, aspect_ratio=width / height)`。

任务返回校正后的原物体。检查边缘是否平直、圆形是否变椭圆。视频和序列会被当前帧的静图替换。
