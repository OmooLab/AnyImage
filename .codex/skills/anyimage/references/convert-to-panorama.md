# Convert to Panorama · 立体全景

镜头要在场景内环视并有少量位移时，准备 2:1 等距柱状全景图。其他比例会居中裁切。

`anyimage.convert_to_panorama(source)` 用当前帧生成环绕网格，返回该物体，同时替换场景 World。旋转网格时环境会跟随。

从原 Empty 中心附近观察，检查地平线、左右接缝和近景拉伸。可将 Depth Scale 暂调到 0 对照球形全景，再决定需要多少起伏。
