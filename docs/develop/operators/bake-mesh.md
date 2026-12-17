# 烘焙网格

`features/bake_mesh/operators.py` 中的 `BakeMesh` 与 `anyimage.bake_mesh(obj)` 共用 `bake_image_object()`，将面片、凹凸面、浮雕、立体全景和立体裁切的几何节点结果转为可编辑网格。API 同步返回原对象，保留后续修改器。

## 几何和贴图

`geometry.py` 只求值修改器栈开头的 Any Image 形态修改器。它们须在视图和渲染中启用。单区网格沿用原 UV，多区网格按正反面和对称区域排列 UV，翻转对应的贴图区块。

`materials.py` 定位材质使用的颜色和法线纹理，动画贴图取当前帧。颜色贴图按 UV 布局拼接，保留源图的 RGBA、颜色空间和 Alpha 模式。单区直接复用静态颜色图。

使用对象空间法线、重排 UV 或网格带有 `o_normal_reduction` 时，Cycles 将法线贴图烘焙到目标切线空间。每个区块使用原法线图的分辨率。临时材质设为 `Normal Scale = 1`、`Bump Scale = 0`，把边缘和侧壁的法线衰减写入贴图。其余单区静态切线空间法线直接复用。

## 材质与资源

转换法线后关闭 `Object Space`，原材质的法线强度与 Bump 仍可调节。网格清理 `o_normal_transform`、`o_normal_reduction` 和几何构建属性。立体全景还会移除 `o_emission`。

更新贴图时，独占的 Image 原位写入，共享的材质和贴图按需为当前对象复制。失败时恢复原图和引用并清理临时资源。成功后移除已应用的修改器、`o_image_object` 标记及失去所有使用者的深度图。
