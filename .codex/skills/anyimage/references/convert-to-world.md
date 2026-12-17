# Convert to World · 世界环境

只需要环境照明和远景时，用 `anyimage.convert_to_world(source)`。它读取当前帧，返回新建的 World，并替换当前场景的世界环境。

优先用 2:1 等距柱状全景图，其他比例会居中裁切。检查地平线和主光方向。需要近景视差时选[立体全景](convert-to-panorama.md)。
