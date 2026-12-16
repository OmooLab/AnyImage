# 烘焙网格

`operators/bake_mesh/operators.py` 中的 `BakeMesh` 将面片、凹凸面、浮雕、立体全景和立体裁切的几何节点结果转为可编辑网格。后续修改器保留在对象上。

## 几何和贴图

`geometry.py` 单独求值需要应用的修改器。单区网格沿用原 UV，多区网格按正反面和对称区域排列 UV，翻转对应的贴图区块。

`materials.py` 定位材质使用的颜色和法线纹理，动画贴图取当前帧。颜色贴图按 UV 布局拼接，保留源图的 RGBA、颜色空间和 Alpha 模式。单区直接复用静态颜色图。

对象空间法线、需要重新排布 UV 或带有 `o_normal_reduction` 的法线贴图通过临时 Cycles 材质烘焙到目标切线空间。每个区块使用原法线图的分辨率。临时材质使用 `Normal Scale = 1`、`Bump Scale = 0`，烘焙期间暂时隐藏网格上的 `o_normal_reduction`。其余单区静态切线空间法线直接复用。

## 材质与资源

原材质保留节点、连线和参数。转换法线后关闭 `Object Space`，由 `O Texture to Layer` 实时应用法线强度、边缘衰减和 Bump。网格保留材质读取的 `o_normal_reduction` 和 `o_emission`，清理已用于法线变换的 `o_normal_transform` 和几何构建属性。

更新贴图时，独占的 Image 原位写入，共享的材质和贴图按需为当前对象复制。失败时恢复原图和引用并清理临时资源。成功后移除已应用的修改器、`o_image_object` 标记及失去所有使用者的深度图。
