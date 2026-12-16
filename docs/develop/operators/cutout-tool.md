# 立体裁切

**立体裁切**在 Image Empty 的当前帧上圈定 Selection，按轮廓创建**面片**、**体块**、**对称凹凸**或**凹凸体块**。本地创建入口位于 `operators/cutout_tool/operators.py`，AI 任务入口位于 `ai_operators.py`。WorkspaceTool 声明位于 `tools.py` 和 `ai_ui.py`，两个入口分别绘制 Shape 菜单，预设标签与节点组对应关系统一位于 `shape.py`。

`CutoutSelectionToShape.invoke()` 检查选区和 AI 环境，将已读取的像素与选区交给 `run()`。`CutoutSource.capture()` 保存裁剪区域、变换和目标集合。`yield from self.call("generate_cutout_artifacts", parameters)` 返回后，任务检查目标集合并用快照创建形状。

```mermaid
flowchart TD
    selection["圈出选区，选择形状"] --> mask["选区与源 Alpha 决定轮廓"]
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
| **体块** | `O Cutout`，Thickness 1 | 可选对象空间法线 |
| **对称凹凸** | `O Depth Cutout` 与 `O Cutout Symmetry` | 深度与对象空间法线 |
| **凹凸体块** | `O Depth Cutout` | 深度与对象空间法线 |

**面片**与**体块**可以不带 AI 产物生成；Depth 预设和**法线贴图**需要就绪的几何模型，Shape 菜单按该状态提供选项。

## 轮廓与网格

`geometry.py` 组合源 Alpha 与 Selection，提取连通轮廓与孔洞，按**边长**生成 `BaseShape`。**边长**是世界空间的网格目标边长，**最小相对边长**会按内容范围提高其下界。

`mesh.py` 按四邻域合并遮罩中相邻行的连续区间，筛选连通区域和孔洞。开启**精细轮廓**时保留小孔与细节轮廓，关闭时填洞并简化。`contours.py` 提取并平滑轮廓，使用 Blender 的 KDTree 筛选近邻，再用原始坐标判断顶点是否重合。`mesh.py` 整理边界约束，通过 `tangle.py` 生成 Delaunay 三角网格并检查拓扑。

`balloon.py` 按**体块鼓起算法**设置选择 Poisson 或 Teddy，生成所有预设共用的 POINT 属性 `o_balloon`。两种算法共用三角网格的边与邻点求和逻辑。Poisson 使用共轭梯度法求解内部顶点高度，边界高度固定为零。`boundary_padding.py` 根据**边界扩展**宽度限制距离计算范围，沿轮廓内法线重采样颜色与深度。

## AI 与对象创建

Blender 在提交时留存选区像素、放置位置与材质高光阈值。等待期间删除原图仍能在原集合生成新物体。识别图和颜色贴图使用相同的选区范围，包含栅格化选区时为抗锯齿预留的边缘。AI 任务使用裁剪区域的源 Alpha，返回对象空间法线。`generate_depth` 开启时同时返回深度贴图和相机内参。法线转换为网格本地 XZ 坐标系，保存为 `object-normal.png`。深度参考区域使用所选**透明度阈值**，**处理分辨率上限**只影响分析分辨率。

`object.py` 统一构建轮廓、扩展边界、创建材质与网格、配置修改器并提交 Undo。Depth 与 Normal 作为可选产物传入，深度形状据此计算缩放、参考值与对称方向。本地与 AI 入口共用这条构造流程，并从资产加载对应节点组。请求的法线产物缺失时报告警告并继续生成物体。基础网格位于局部 XZ 平面，厚度沿 Y 展开；对象矩阵把网格放入 Image Empty 的图片平面，**对称凹凸**额外叠加对称节点组与方向参数。Object Normal 随方向同步转换。

材质使用 IOR 1.2，颜色与对象空间法线接入 `O Texture to Layer`。没有法线贴图时使用网格法线，颜色 Bump 独立生效。`O Cutout Symmetry` 用一个 FACE 域 Vector 属性 `o_normal_transform` 传递对齐旋转、单轴缩放与镜像信息，由材质逐像素变换法线；边缘与侧壁通过 `o_normal_reduction` 控制法线强度。属性协议见[节点资产](../node-assets.md)。
