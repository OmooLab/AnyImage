# Convert to Relief · 平底浮雕

做雕花、徽章底板或有起伏的装饰墙面时，用 `anyimage.convert_to_relief_plane(source)` 将当前帧转成平底浮雕网格。斜拍的板面可先做[透视校正](rectify.md)。

从侧面看底板是否平直，用 Depth Scale 调起伏、Thickness 调底厚。需要沿主体外轮廓成形时，改用 [Cutout](cutout.md)。
