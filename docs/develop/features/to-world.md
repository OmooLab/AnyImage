# 转为世界环境

`features/to_world.py` 将 Image Empty 当前帧制成环境贴图，创建并启用新的场景 World，再移除源物体。`anyimage.to_world()` 同步返回新 World。

`common/panorama.py` 从画面中心取最大的 2:1 矩形，按等距柱状投影读取。例如 1920 × 1080 的图片取中间 1920 × 960 像素，上下各裁掉 60 像素。[立体全景](to-panorama.md)共用这套裁剪规则。

## 背景与照明

`O World Vector` 根据旋转和地平线弯曲量计算采样方向。同一个环境纹理节点的颜色输出同时接到 `O Background` 的两个输入。

- `Color` 决定相机看到的背景。
- `Light` 决定场景接收的环境光。

两个分支各有一个 `Strength` 输入，背景亮度和照明强度可独立调节。Cycles 中开启 `Transmission` 后，透过玻璃观察环境时，透射光线也使用背景分支。
