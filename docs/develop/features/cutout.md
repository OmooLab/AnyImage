# 立体裁切

立体裁切将 Image Empty 当前帧的选区转成带材质的网格。网格与原图中的选区对齐，颜色取自原图，厚度、表面起伏和对称结构由几何节点生成。

## 实现流程

源码位于 `src/anyimage/features/cutout/`。界面通过 `CutoutGesture` 获取圈选路径，Python API 通过 `anyimage.cutout()` 接收选区顶点，省略顶点时处理整帧。

```mermaid
flowchart TD
    read["读取当前帧，按选区外接矩形裁剪"] --> mask["原图 Alpha × 选区覆盖率"]
    mask --> contour["按透明度阈值提取轮廓"]
    contour --> mesh["三角剖分，计算 UV 和顶点鼓起高度"]
    read --> color["从原图生成颜色贴图"]
    read -->|按需| ai["MoGe 估计法线和深度"]
    mesh --> object["创建网格物体，设置材质和修改器"]
    color --> object
    ai --> object
```

需要推理时，`ai_operators.py` 将矩形裁图送到 Server，选区遮罩留在 Blender 端。本地计算和 AI 推理的结果都交给 `object.py` 的 `create_cutout_shape()` 创建物体。基础网格位于局部 XZ 平面，厚度沿 Y 轴展开。

| 形状 | AI 产物 | 几何节点 |
| --- | --- | --- |
| 面片 | 法线贴图可选 | `O Cutout`，厚度为零 |
| 体块 | 法线贴图可选 | `O Cutout`，向两面鼓起或向背面加厚 |
| 凹凸体块 | 法线、深度图和相机内参 | `O Depth Cutout`，按深度重建表面 |
| 对称凹凸 | 法线、深度图和相机内参 | `O Depth Cutout` 重建表面，`O Cutout Symmetry` 对齐后镜像 |

## 技术细节

### 两个同名的 Thickness 输入

`O Cutout` 和 `O Depth Cutout` 各有两个名为 `Thickness` 的输入。

- **Balloon** 用倍数控制鼓起幅度。顶点属性 `o_balloon` 记录了 `balloon.py` 用 Poisson 或 Teddy 算出的鼓起高度。轮廓上的高度为零，正反两面在边缘重合。
- **Shell** 用距离控制向背面加厚的深度。按名称查找会命中 Balloon 的输入，写入 Shell 厚度时要指定 `subtype="DISTANCE"`。

### 深度图的边界扩展

为避免轮廓边缘采到背景，`boundary_padding.py` 沿轮廓法线向内取样。颜色贴图直接写入采样值。深度图的 RGB 存的是相机空间坐标，照搬 XYZ 会让扩展后的点仍落在源像素的射线上。

扩展深度图时只取样 Z 和有效性，再用**目标像素的位置**和相机内参重算 X、Y，使三维点落在目标像素的射线上。

### 对称面的拟合与镜像法线

`common/depth_geometry.py` 用网格顶点的 UV 采样深度，结合顶点的 X、Z 坐标拟合平面。拟合时逐轮降低偏离平面较远的样本权重，减小局部凸起对初始方向 `Direction` 的影响。

镜像两侧共用一张对象空间法线贴图。接缝处的顶点由两侧共享，单个顶点无法同时记录两种法线变换。为此，`O Cutout Symmetry` 把变换写在**面**上，用 `o_normal_transform` 的 Z 分量符号区分两侧。材质按面读取变换，逐像素修正法线。详见[节点资产](../node-assets.md)。
