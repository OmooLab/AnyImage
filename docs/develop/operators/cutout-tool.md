# 立体裁切

**立体裁切**按 Image Empty 当前帧的轮廓创建网格。界面和 Python API 共用 `features/cutout/` 下的选区计算、形状创建和材质处理。

- 界面通过 `SelectCutoutSelection` 圈选并弹出形状菜单。套索对应 `BALLOON`，折线对应 `SHELL`。`CreateCutoutShape` 在本地创建，`CutoutSelectionToShape` 处理需要 AI 的形状。
- `anyimage.cutout(source)` 的完整版入口在 `ai_operators.py`，Lite 入口在 `operators.py`，两者共用 `prepare_cutout()` 读取选区和工具设置。省略 `points` 时使用整帧，默认 `shape="FLAT"`、`mode="BALLOON"`。它始终返回 Job，本地形状可以立即取得结果。

```mermaid
flowchart TD
    selection["整帧或多边形选区"] --> mask["选区与源 Alpha 决定轮廓"]
    mask --> ai{"需要深度或法线？"}
    ai -->|否| color["从保留的选区像素创建颜色贴图"]
    ai -->|是| input["将外接矩形区域提交给 MoGe"]
    input --> geometry["取得深度或法线"]
    geometry --> color
    color --> mesh["沿轮廓建网格，应用材质与形状修改器"]
```

| 预设 | 节点组 | AI 产物 |
| --- | --- | --- |
| **面片** | `O Cutout`，Thickness 0 | 可选对象空间法线 |
| **体块** | `O Cutout`，`BALLOON` 的 Thickness 为 1，`SHELL` 为 0.5 | 可选对象空间法线 |
| **对称凹凸** | `O Depth Cutout` 与 `O Cutout Symmetry` | 深度与对象空间法线 |
| **凹凸体块** | `O Depth Cutout` | 深度与对象空间法线 |

菜单根据模型就绪状态和场景的**法线贴图**设置选择入口。`shape.py` 定义形状和节点组的对应关系。Lite 提供本地面片与体块。

## 轮廓与网格

`geometry.py` 将源 Alpha 与选区覆盖率相乘，按**透明度阈值**确定可见区域。**边长**是世界空间的网格目标边长，**最小相对边长**根据可见区域的最长边限制网格密度。

`mesh.py` 按四邻域合并遮罩中相邻行的连续区间，筛选连通区域和孔洞。开启**精细轮廓**时保留小孔与细节轮廓，关闭时填洞并简化。`contours.py` 提取并平滑轮廓，使用 Blender 的 KDTree 筛选近邻，再用原始坐标判断顶点是否重合。`mesh.py` 整理边界约束，通过 `tangle.py` 生成 Delaunay 三角网格并检查拓扑。

`balloon.py` 按**体块鼓起算法**设置选择 Poisson 或 Teddy，生成所有预设共用的 POINT 属性 `o_balloon`。两种算法共用三角网格的边与邻点求和逻辑。Poisson 使用共轭梯度法求解内部顶点高度，边界高度固定为零。`boundary_padding.py` 根据**边界扩展**宽度限制距离计算范围，沿轮廓内法线重采样颜色与深度。

## AI 与对象创建

`ai_operators.py` 中的 `create_ai_cutout()` 先用 `CutoutSource.capture()` 保存选区像素、变换、目标集合、颜色补偿和高光阈值，再执行 `yield from runtime.call("generate_cutout_artifacts", parameters)`。任务返回后检查目标集合。等待期间若删除了原图，只要集合仍在场景中，就能根据快照创建物体。

识别图和颜色贴图取相同的裁剪区域，AI 输入保留源 Alpha。Server 输出对象空间法线 `object-normal.png`，开启 `generate_depth` 时还输出深度贴图和相机内参。深度参考区域使用所选**透明度阈值**，**处理分辨率上限**只影响分析分辨率。

`object.py` 的 `create_cutout_shape()` 统一构建轮廓、扩展边界、创建材质与网格、配置修改器并提交 Undo。基础网格位于局部 XZ 平面，厚度沿 Y 展开。对象矩阵把网格放入 Image Empty 的图片平面。深度形状根据深度贴图和相机内参计算缩放与参考深度，**对称凹凸**额外拟合方向并添加对称修改器。

材质使用 IOR 1.2，颜色与对象空间法线接入 `O Texture to Layer`。缺少法线贴图时使用网格法线，颜色 Bump 独立生效。`O Cutout Symmetry` 用 FACE 域 Vector 属性 `o_normal_transform` 传递对齐旋转、单轴缩放与镜像信息，由材质逐像素变换法线。边缘与侧壁通过 `o_normal_reduction` 控制法线强度。属性协议见[节点资产](../node-assets.md)。
