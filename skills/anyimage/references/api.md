# Any Image Python API

在 Blender 主线程调用 `anyimage.函数名(...)`。除标注 **完整版** 的功能外，Lite 也提供相同接口。`*` 后面的参数按名称传递。

- [导入与输入](#导入与输入)、[返回值与串行执行](#返回值与串行执行)
- [立体裁切与烘焙](#立体裁切与烘焙)、[调整节点输入](#调整节点输入)、[整图转换](#整图转换)、[透视相机](#透视相机)
- [图片编辑与调色](#图片编辑与调色)、[合成器融合组](#合成器融合组)、[视频与序列](#视频与序列)、[AI 环境](#ai-环境)

## 导入与输入

从已启用的扩展中取模块。仓库名因安装方式而异。开发环境已直接加载并注册源码时，用 `import anyimage`。

```python
import bpy
from importlib import import_module

name, = [a.module for a in bpy.context.preferences.addons
         if a.module.rsplit(".", 1)[-1] == "anyimage"]
anyimage = import_module(name)
print(anyimage.__file__, hasattr(anyimage, "cutout"), hasattr(anyimage, "ai_status"))
```

先确认有 `cutout`。缺少它时检查实际加载的插件路径和版本。有 `ai_status` 表示完整版。

- `source` 是带图片的空物体（Image Empty）。已有参考图可用 `source = bpy.context.active_object`，确认 `source.type == "EMPTY"`、`source.empty_display_type == "IMAGE"` 且有 `source.data`。
- `target` 可传 Image Empty、活动材质带贴图的物体、着色器中的 Image Texture 或 Environment Texture 节点。传物体时按需隔离共享材质。指定某张贴图时直接传节点，会影响该节点的所有使用者。粘贴的目标另见「图片编辑与调色」。
- `points` 是原图像素坐标 `[(x, y), ...]`，左上角为原点，向右、向下为正。多边形沿轮廓给至少三个点，自动闭合。若看的是缩略图，先按宽高比例换回原图坐标。

从磁盘读图时，传入绝对路径，用 `source = load_reference(path)` 取得独立的 Image Empty。

```python
from math import radians

def load_reference(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    obj = bpy.data.objects.new(image.name, None)
    obj.empty_display_type = "IMAGE"
    obj.data = image
    obj.empty_display_size = 5.0
    obj.use_empty_image_alpha = True
    obj.rotation_euler.x = radians(90)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj
```

新建的 Image Empty 默认平放在 XY 面，正面朝 +Z。示例把图立起来，从 −Y 看向原点。用正交相机按原图宽高比取景，`sensor_fit="AUTO"`，`ortho_scale` 从 `source.empty_display_size` 起调。已有参考图按它自己的变换摆相机。

## 返回值与串行执行

**同步**直接返回结果。**Job** 成功后从 `job.result` 取结果，失败或取消时看 `job.state` 和 `job.error`。`job.cancel()` 请求取消。**Operation** 跟踪环境管理操作，用 `on_done(operation)` 检查 `state` 和 `error`，没有 `wait()`。

后台脚本（`bpy.app.background` 为真）用 `job.wait()`。失败或取消会抛出 `RuntimeError`，后续语句自然停止。以下两例任选一种，假设 `source` 为可编辑静图，完整版的模型已就绪。

```python
anyimage.remove_bg(source).wait()
obj = anyimage.cutout(source, shape="DEPTH_SOLID").wait()
print(obj.name)
```

交互界面和连接到该界面的 MCP 用 `on_done`，回调内也不能调用 `wait()`。提交后交还控制权，等 Blender 定时器推进。回调可能在函数返回前执行，始终读取回调参数。下一步依赖上一步的像素时，在上一步成功后再提交。

```python
def after_cutout(job):
    if job.state == "succeeded":
        print(job.result.name)
    else:
        print("cutout", job.state, job.error)

def after_remove(job):
    if job.state == "succeeded":
        anyimage.cutout(job.result, shape="DEPTH_SOLID", on_done=after_cutout)
    else:
        print("remove_bg", job.state, job.error)

anyimage.remove_bg(source, on_done=after_remove)
```

## 立体裁切与烘焙

```text
anyimage.cutout(source, points=None, *, shape="FLAT", mode="BALLOON",
                edge_length=None, alpha_threshold=None, fine_outline=None,
                generate_normal=None, model=None, on_done=None)
```

返回 **Job**，结果为带修改器的新网格物体，保留源图。取当前帧。**Lite 调用时省去 `generate_normal` 和 `model`**。

| 参数 | 取值 |
| --- | --- |
| `points` | 省略时取整图 Alpha，传点时取多边形内的可见部分 |
| `shape` | `"FLAT"` 面片、`"SOLID"` 体块。完整版另有 `"DEPTH_SOLID"` 凹凸体块、`"DEPTH_SYMMETRY"` 对称凹凸 |
| `mode` | `"BALLOON"` 鼓起、`"SHELL"` 向背面加厚 |
| `edge_length` | 世界空间的目标边长，至少 `1e-6` |
| `alpha_threshold` | 0 到 1，值越高，剔除的半透明边缘越多 |
| `fine_outline` | 布尔值，保留较细的轮廓和孔洞 |
| `generate_normal` | 完整版的面片和体块可传 `True` 或 `False`，省略时依场景开关和模型就绪状态决定。两种深度形状始终请求法线 |
| `model` | 仅完整版。Fast 用 `"MOGE2_VITS_NORMAL"`，Base 用 `"MOGE2_VITB_NORMAL"`，Pro 用 `"MOGE3_VITL"`。指定已安装的模型只影响本次调用 |

省略边长、透明度阈值、精细轮廓和模型时沿用场景工具设置。模型默认跟随偏好设置，设备和颜色补偿也读取偏好设置。

同一张已去背的图可多次裁切。以下后台示例假设已按原图像素标好两块石头的轮廓。

```python
rock = anyimage.cutout(source, rock_points, shape="DEPTH_SOLID").wait()
chip = anyimage.cutout(source, chip_points, shape="SOLID", mode="BALLOON").wait()
```

`bake_mesh(obj)` **同步**原地烘焙，返回同一物体。先存参数版，烘焙后重新取 `obj.data` 和 `obj.active_material`。

- 物体模式下，传当前视图层中可编辑的本地 Any Image 网格。插件的形态修改器在栈首，启用视图和渲染。
- 保留一个绑定到网格的本地材质和原始贴图连线，添加形态键前完成烘焙。
- 烘焙移除形态修改器，保留后续修改器。动画贴图只留当前帧。

## 调整节点输入

修改生成物体的节点实例，保留原节点组。4.5 的修改器使用 ID 属性，5.2 使用 RNA 输入槽。以下示例借用插件内部的 `common.node` 处理版本差异，它不属于顶层公开 API。适用于未烘焙的 `DEPTH_SOLID` 或 `DEPTH_SYMMETRY`，模式为 Balloon。

```python
from importlib import import_module

gn = import_module(anyimage.__name__ + ".common.node")
mods = {m.node_group.name: m for m in obj.modifiers
        if m.type == "NODES" and m.node_group}
depth = mods["O Depth Cutout"]
gn.set_modifier_input(depth, "Thickness", 1.1, subtype="NONE")

sym = mods.get("O Cutout Symmetry")
if sym:
    key = gn.modifier_input_identifier(sym.node_group, "Direction")
    direction = tuple(gn.get_modifier_input(sym, key))
    print("Direction", direction)

layer = next(n for n in obj.active_material.node_tree.nodes
             if n.type == "GROUP" and n.node_tree
             and n.node_tree.name == "O Texture to Layer")
roughness = layer.inputs["Roughness Scale"]
if not roughness.is_linked:
    roughness.default_value = 0.85

obj.update_tag(refresh={"DATA"})
bpy.context.view_layer.update()
evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
print(tuple(evaluated.dimensions), len(evaluated.data.vertices))
```

- 面片和普通体块找 `O Cutout`。两个裁切组都有同名 `Thickness`，`subtype="NONE"` 为鼓起倍数，`subtype="DISTANCE"` 为壳厚距离。只改当前模式对应的输入。
- 对称组保留拟合初值做对照。写候选值用 `gn.set_modifier_input(sym, "Direction", tuple(unit_vector))` 和 `gn.set_modifier_input(sym, "Offset", offset)`。每次修改后刷新再取求值网格。
- 同一材质的所有使用者共享组实例的输入。烘焙前保留插件材质和贴图连线。内置法线烘焙会暂用 Cycles，最终按场景引擎渲染。

### 对称裁切后对回原机位

估算 `Offset` 时，暂时关闭对称修改器，读取镜像前的求值网格。设 `Direction` 为 `d`，局部法向 `n = normalize((d.x, d.z, d.y))`。取各中线点局部坐标与 `n` 的点积中位数作为初值，恢复修改器后检查轮廓。若保留了错误的一侧，反转方向并重新估算偏移。

`DEPTH_SYMMETRY` 会把对称面转正。需要与原图叠合时，在首次摆位前保存 `initial = obj.matrix_world.copy()`。每次改变方向或偏移后，从同一个初始矩阵计算物体姿态。下面沿用上例的 `sym` 和 `gn`。

```python
from math import pi
from mathutils import Matrix, Vector

def align_to_reference(obj, initial, sym):
    def read(name):
        key = gn.modifier_input_identifier(sym.node_group, name)
        return gn.get_modifier_input(sym, key)

    x, y, z = read("Direction")
    n = Vector((x, z, y)).normalized()
    rotate = Vector((0, 1, 0)).rotation_difference(n).to_matrix().to_4x4()
    shift = Matrix.Translation(n * read("Offset"))
    turn = Matrix.Rotation(pi / 2, 4, "Z")
    obj.matrix_world = initial @ turn @ shift @ rotate @ turn.inverted()
    bpy.context.view_layer.update()
```

这一步还原方向和位置。`Scale` 对宽度的调整仍然保留。按原图轮廓校准时先用 1。

## 图片编辑与调色

| 函数 | 返回 | 作用 |
| --- | --- | --- |
| `paste_clipboard_image(target=None, *, location=None)` | 同步 | 返回新建或修改的物体、节点或笔刷。目标见下文 |
| `frame(source, bounds=None, *, layers=(), on_done=None)` | Job | 返回原物体。`bounds=(left, top, right, bottom)` 省略取整图，可外扩但须与原图重叠。`layers` 中的其他 Image Empty 正交投到主图平面，合成成功后**移除这些物体** |
| `mask(source, points, *, mode=None)` | 同步 | 返回原物体。`"SET"` 保留圈内透明度并隐藏圈外，`"EXTEND"` 显示圈内，`"SUBTRACT"` 隐藏圈内。默认取场景模式 |
| `rectify(source, points, *, aspect_ratio=None)` | 同步 | 返回原物体。传凸四边形的四个角，顺序不限。默认估计宽高比，可指定 `宽 / 高`，范围 0.05 到 20 |
| `set_color_ref(target)` | 同步 | 返回原目标。将静图引用或动画当前帧的静图副本设为场景色彩参考 |
| `match_color_ref(target, *, color=0.5, lightness=0.0, on_done=None)` | Job | 返回原目标。先设置另一张图作参考。色彩和明度强度均为 0 到 1，序列共用当前帧算出的映射 |
| `remove_bg(target, *, on_done=None)` **完整版** | Job | 去背景，遮罩乘入原图 Alpha，返回原目标 |
| `upscale(target, *, on_done=None)` **完整版** | Job | 宽高各变为 2 倍，返回原目标。输入长边须小于 Maximum AI Input Size，HDR 用 Linear Rec.709 |

粘贴时，省略目标在物体模式新建 Image Empty，`location=(x, y, z)`。单个视频文件链接原路径。传着色器、几何或合成器节点树时新建图像节点，传启用节点的 World 新建环境纹理，`location=(x, y)`。传带静图的 Image Empty、图像节点或活动绘画笔刷时直接替换，省略 `location`。

## 整图转换

**所有 `to_*` 成功后都会移除源物体**。源物体须属于当前场景，且未被其他场景共用。使用返回值继续处理。

| 函数 | 返回 | 结果 |
| --- | --- | --- |
| `to_plane(source, *, on_done=None)` | Job | 矩形面片，序列保留动画 |
| `to_depth_plane(source, *, on_done=None)` **完整版** | Job | 透视凹凸面 |
| `to_relief_plane(source, *, on_done=None)` **完整版** | Job | 平底浮雕 |
| `to_world(source)` | 同步 | 新 World，替换当前场景环境 |
| `to_panorama(source, *, on_done=None)` **完整版** | Job | 立体全景网格，同时替换场景 World |

除普通面片外均取当前帧。两种环境转换按等距柱状投影读取，居中裁成 2:1。

### 世界环境

`to_world` 同步返回 World。按节点组名查找节点。`O Background` 的两个输入都叫 `Strength`，按位置区分。以下数值仅作示例。

```python
from math import radians

world = anyimage.to_world(source)
groups = {n.node_tree.name: n for n in world.node_tree.nodes if n.type == "GROUP"}
vector = groups["O World Vector"].inputs
vector["Rotation"].default_value.z = radians(30)
vector["Horizon Bend"].default_value = 0
background = groups["O Background"].inputs
background[1].default_value = 1.0  # Camera background
background[3].default_value = 0.6  # Environment light
```

### 透视相机

适用于上面 `load_reference` 创建的居中参考图，保持原始变换、原图宽高比、方形像素和 `Depth Scale = 1`。用返回物体的**基础网格宽度**和 `Reference Depth` 匹配镜头。求值后的包围盒包含远景，宽度可能大出数倍。

```python
from importlib import import_module
from math import radians

def match_camera(camera, plane):
    gn = import_module(anyimage.__name__ + ".common.node")
    mod = plane.modifiers[0]
    key = gn.modifier_input_identifier(mod.node_group, "Reference Depth")
    distance = gn.get_modifier_input(mod, key)
    xs = [v.co.x for v in plane.data.vertices]
    camera.location = (0, -distance, 0)
    camera.rotation_euler = (radians(90), 0, 0)
    camera.data.type = "PERSP"
    camera.data.sensor_fit = "HORIZONTAL"
    camera.data.lens = camera.data.sensor_width * distance / (max(xs) - min(xs))
```

传入新建相机和 `plane = anyimage.to_depth_plane(source).wait()` 的结果。按场景深度调整相机裁剪范围。若还需一份天空或背景，转换前先复制并链接源物体。

## 合成器融合组

- `create_seamless_group(objects, *, name=None)` **同步**返回合成器节点。传当前视图层内可渲染物体的非空列表。名称默认取首个物体名。
- `set_seamless_group(objects, group)` **同步**返回物体元组。`group` 传当前场景的融合组节点，保留其他组关系。`None` 让这些物体退出所有融合组。

## 视频与序列

整段处理先保存工程。`extract_frames(target, *, on_done=None)` 返回 **Job**，将外部视频播放范围导出为 PNG 序列，替换视频并返回原目标。输出位于工程旁 `AnyImage/`，移动工程时带上序列。

去背景、放大、匹配色彩、转面片和以序列为主图的重设画框逐帧处理。视频先提取帧。静图作主图时，`frame` 只取其他图层当前帧。`mask` 和 `rectify` 会用当前帧的静图替换动画。

- `unused_sequences()` **同步**返回当前工程未引用的候选清单 `{目录路径: {文件路径: 字节数}}`，路径为 `Path`。
- `clean_unused_sequences(preview)` **同步**接收上一步的完整清单，复核后返回删除目录数。清单变化时重新预览。**删除无法撤销**，其他工程、备份或撤销历史可能依赖这些帧。核对范围并取得用户授权后才清理。

## AI 环境

本节接口仅限**完整版**。

`status = anyimage.ai_status()` **同步**返回字典。先检查 `status["environment_ready"]`，再按模型键查看 `status["models"][key]` 的 `installed` 和 `validation_error`。

`remove_bg` 使用插件偏好设置中的 `background_model`。Base 默认使用 `"BIREFNET_LITE"`，Pro 使用 `"BEN3"`。选用 Pro 时可通过 `anyimage.download_model("BEN3")` 下载模型。

| 函数 | 返回 | 作用 |
| --- | --- | --- |
| `setup_ai_server(location=None, *, use_mirror=False, on_done=None)` | Operation | 环境缺失时安装，默认按偏好设置定位。可指定 `.anyimage` 或父目录。`use_mirror=True` 为 Python 和依赖启用国内镜像。成功后另启模型下载 Job，完成后重新读取 `ai_status()` |
| `download_model(model, *, on_done=None)` | Job | 用 `status["models"]` 中的键下载，例如 `"BIREFNET_LITE"`，返回模型键 |
| `unload_models(*, on_done=None)` | Operation | Server 处于 `IDLE` 时释放模型内存，保留本地文件 |

安装和下载需已获授权且 Blender 允许联网。
