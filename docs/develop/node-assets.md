# 节点资产

Any Image 用 Python 定义节点组，构建时将它们保存到 `O_AnyImage.blend`。插件运行时，`common/node.py` 的 `load_node_group()` 按名称从资产库载入节点组。

```mermaid
flowchart TD
    source["节点源码<br/>nodes/O_AnyImage/"] -->|omoonodes dev| edit["Blender 开发库<br/>workspaces/b45/O_AnyImage/"]
    edit -->|"dev --sync"| source
    source -->|omoonodes build| dist["构建产物<br/>dist/b45/O_AnyImage/"]
    dist -->|复制 O_AnyImage.blend| addon["插件资产<br/>src/anyimage/assets/"]
    addon -->|load_node_group| project["当前 Blender 工程"]
```

**验证新资产时用空工程。** 加载器优先复用工程里的同名节点组，包括嵌套依赖。例如先加载 `O Plane` 再加载 `O Depth Plane`，后者内部的面片节点会引用工程里已有的 `O Plane`。

## 源码索引

`nodes/O_AnyImage/collection.json` 将 `O_AnyImage.blend` 映射到库内的 `O_AnyImage/` 目录。下表路径相对于 `nodes/O_AnyImage/O_AnyImage/`。

| 节点组 | 源码 | 作用 |
| --- | --- | --- |
| `O Plane` | `geometry/o_plane.py` | 按图像比例细分[面片](features/to-plane.md) |
| `O Depth Plane` | `geometry/o_depth_plane.py` | 重建[凹凸面](features/to-depth-plane.md)，在深度突变处切边 |
| `O Depth Relief` | `geometry/o_depth_relief.py` | 给[浮雕](features/to-relief-plane.md)保留平整底面 |
| `O Cutout` | `geometry/o_cutout.py` | 给[裁切轮廓](features/cutout.md)加厚或鼓起 |
| `O Depth Cutout` | `geometry/o_depth_cutout.py` | 沿轮廓重建有深度的表面 |
| `O Cutout Symmetry` | `geometry/o_cutout_symmetry.py` | 对齐、镜像并焊接接缝 |
| `O Depth Panorama` | `geometry/o_depth_panorama.py` | 按径向深度生成[全景地形](features/to-panorama.md) |
| `O Texture to Layer` | `shader/o_texture_to_layer.py` | 将颜色、透明度和法线贴图转成材质输入 |
| `O Shadeless` | `shader/o_shadeless.py` | 保持相机可见的原色，保留阴影与反射 |
| `O World Vector` | `shader/o_world_vector.py` | 计算[环境贴图](features/to-world.md)的采样方向 |
| `O Background` | `shader/o_background.py` | 分别控制背景亮度和环境光 |
| `O Seamless` | `compositor/o_seamless.py` | 在合成器中[融合物体接缝](features/seamless.md) |

## 编辑和构建

`blender` 依赖组锁定 OmooNodes 版本。节点源码采用 nodebpy 写法，通过 `TreeBuilder` 声明接口并连接节点。可以直接修改 Python，也可以在 Blender 里编辑开发库。以下命令均在项目根目录执行。

### 在 Blender 中编辑

先从源码生成开发库。重新执行此命令会覆盖开发库中尚未同步的修改。

```bash
uv run --group blender omoonodes dev nodes/O_AnyImage
```

在 Blender 中打开 `workspaces/b45/O_AnyImage/O_AnyImage.blend`。编辑并保存后，反向同步到源码，再检查差异。

```bash
uv run --group blender omoonodes dev nodes/O_AnyImage --sync workspaces
git diff -- nodes/O_AnyImage
```

### 首次导入已有资产

在原始 `.blend` 中把待导出的节点组标记为 Asset 并保存。为新库指定一个尚不存在的目录。

```bash
uv run --group blender omoonodes dump path/to/O_Library.blend -o nodes/O_Library
```

`dump` 生成源码和 `collection.json`，再用源码重建临时资产，核对重建前后的节点逻辑。已有库的后续修改用上面的 `dev --sync` 同步。

### 构建与验证

节点逻辑、接口或布局变化后，执行与 CI 相同的构建命令，再运行节点测试。

```bash
uv run --group blender build-assets
uv run --group blender pytest tests/nodes
```

`build-assets` 对应 `tools/assets.py`。它调用 `omoonodes build`，按默认目标 `b45` 生成资产库，再将 `dist/b45/O_AnyImage/O_AnyImage.blend` 复制到 `src/anyimage/assets/`。Git 跟踪节点源码，忽略生成的资产文件。

`tests/nodes/test_inventory.py` 重新加载插件目录的资产，核对节点组清单、输入顺序、类型、默认值和范围，并让几何节点在测试网格上实际求值。新增节点组或命名属性时，同步检查这里的清单。

## 字段与命名属性

字段在使用它的节点上求值。例如同一个 Position 输出接到 Set Position 前后，读到的坐标就可能不同。跨拓扑变化时，先考虑把计算提前，或在原几何上按明确的索引采样。域转换用 Evaluate on Domain 或指定域的采样节点表达。

`O Depth Plane` 需要在切边后识别原来的断层。断层两侧原本共用一条边，切开后每条边只剩一个相邻面，已经无法再比较两侧的深度。

1. 在 Split Edges 前把断层标记写入面角属性 `_o_depth_cut`。
2. 切开后读取标记，按各自所在面的深度修正边界顶点。
3. 设置顶点位置后，用 Remove Named Attribute 清理 `_o_depth_*`。

普通字段直接连线，多个消费者可共用一个输出。几何节点、嵌套组和测试辅助图一律禁用 Capture Attribute。

Store Named Attribute 只保存跨几何变化必需的数据，或传给下游修改器、材质和烘焙代码的属性。写入时明确类型、域和选区。临时属性使用 `_o_` 前缀，最后一次读取后按名称或通配符清理，保留 UV 和用户属性。

## 镜像两侧的法线

[对称凹凸](features/cutout.md)两侧共用一张对象空间法线贴图。接缝顶点焊接后，两侧的法线仍需分别变换。`O Cutout Symmetry` 将变换写入面域（`FACE`）的 `o_normal_transform`，用一个 `FLOAT_VECTOR` 记录旋转、缩放和镜像。

- X 是旋转轴在 XZ 平面内的方位角，Y 是对齐角度。
- Z 是沿 Y 轴的逆缩放，原始侧为 `1 / max(Scale, 0.000001)`，镜像侧取负。

`O Texture to Layer` 的 Object Space 分支先解码法线，按属性的 X、Y 逆向旋转，再把法线的 Y 分量乘以属性的 Z。以 `Scale = 0.5` 为例，假设逆向旋转后的法线为 `(0.6, 0.8, 0)`。

```text
原始侧   Z = +2   →   (0.6,  1.6, 0)
镜像侧   Z = -2   →   (0.6, -1.6, 0)
```

两侧的结果再绕 Z 轴旋转 90° 并归一化。缺少该属性时直接使用贴图中的对象空间法线。

边缘和侧壁通过 `o_normal_reduction` 衰减法线强度。[烘焙网格](features/bake-mesh.md)将方向和衰减写入切线空间法线贴图，随后清理这两个属性。材质仍保留 `Normal Scale` 控制整体强度。

## 接口与布局约定

- 几何修改器输入默认使用 `SINGLE`。长度、比例、百分比分别用 `DISTANCE`、`FACTOR`、`PERCENTAGE`。同名输入可通过 `subtype` 区分。
- 几何树用 Compare 做比较、Boolean Math 做布尔运算，材质树用 Math。接线使用明确的节点或 socket 引用。
- 输入靠近使用位置，必要时用 Reroute 梳理连线。保留节点默认名称和标题，避免用 String 节点写注解。用 Frame 包裹有共同职责的区域。简单且全部接线的数学节点可折叠，常数、域和模式保持可见。
- 只调整布局时，对照修改前后的运算、默认值和连接关系。接口变化还要核对 socket 顺序、结构及实际求值。
