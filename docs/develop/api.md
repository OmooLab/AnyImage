# Python API

在 Blender 主线程中调用 `anyimage.函数名(...)`。`src/anyimage/api.py` 列出完整版的 25 个公开接口，`api.lite.py` 列出 Lite 的 15 个。

## 从参考图做出网格

先启用插件，选中一个 Image Empty。在 Blender 文本编辑器中运行下面的脚本。示例使用扩展仓库模块名 `user_default`，其他仓库请换成实际模块名。直接从项目 `src/` 加载插件时用 `import anyimage`。

```python
import bpy
from bl_ext.user_default import anyimage

def on_cutout(job):
    if job.state == "succeeded":
        print("Created", job.result.name)
    else:
        print(job.state, job.error)

source = bpy.context.active_object
job = anyimage.cutout(source, shape="SOLID", on_done=on_cutout)
```

`cutout` 保留原图，默认按整张图的透明度生成 `FLAT`。指定 `points` 时传至少三个像素坐标，原点在左上角。`mode` 可选 `BALLOON` 或 `SHELL`。

可用 `edge_length`、`alpha_threshold` 和 `fine_outline` 单独设置边长、透明度阈值和精细轮廓。省略时沿用场景工具设置。Lite 支持 `FLAT` 和 `SOLID`。完整版还可以用 `generate_normal` 控制这两种形状的 AI 法线，深度形状始终请求法线。

**交互模式**下，Blender 主线程通过定时器推进任务。需要完成通知时传 `on_done`，也可以保留 Job，稍后检查 `job.done`。本地任务可能在函数返回前完成，回调里直接读取传入的 `job`。取消任务用 `job.cancel()`。

**后台脚本**可用 `job.wait()` 取得结果，失败或取消时抛出 `RuntimeError`。下面的例子使用已配置 AI 的完整版，`source` 为图像空物体。

```python
anyimage.remove_background(source).wait()
mesh = anyimage.cutout(source, shape="DEPTH_SOLID").wait()
anyimage.bake_mesh(mesh)
```

## 两个版本共用

同步函数直接返回结果，失败时抛出异常。下表中标为 Job 的函数均支持 `on_done=`，结果列表示任务成功后的 `job.result`。

| 函数 | 返回方式 | 结果 |
| --- | --- | --- |
| `paste_clipboard_image(target=None, *, location=None)` | 同步 | 新建或替换的目标。省略目标时新建 Image Empty |
| `mask(source, points, *, mode=None)` | 同步 | 编辑透明度后的原物体 |
| `rectify(source, points, *, aspect_ratio=None)` | 同步 | 透视校正后的原物体 |
| `frame(source, bounds=None, *, layers=())` | Job | 裁切或合成后的原物体，成功后移除附加图层 |
| `set_color_reference(target)` | 同步 | 原目标，参考图取当前帧 |
| `match_color_reference(target, *, color=0.5, lightness=0.0)` | Job | 匹配颜色后的原目标 |
| `cutout(source, points=None, *, shape="FLAT", mode="BALLOON")` | Job | 新建的网格物体，其他可选参数见上文 |
| `bake_mesh(obj)` | 同步 | 原地烘焙后的物体 |
| `convert_to_plane(source)` | Job | 替换参考图的面片 |
| `convert_to_world(source)` | 同步 | 替换参考图并赋给场景的 World |
| `create_seamless_group(objects, *, name=None)` | 同步 | 新建的合成器节点 |
| `set_seamless_group(objects, group)` | 同步 | 传入物体的元组，`group=None` 表示退出所有融合组 |
| `extract_frames(target)` | Job | 换成 PNG 序列的原目标 |
| `unused_sequences()` | 同步 | 未使用的序列目录和文件大小快照 |
| `clean_unused_sequences(preview)` | 同步 | 复核快照后永久删除的目录数 |

`source` 使用 Image Empty。`frame` 的 `bounds` 为 `(left, top, right, bottom)`。调色、提帧、去背景和放大可用 Image Empty、带贴图的物体或着色器纹理节点作为 `target`。传物体按需隔离共享材质，传节点会影响该节点的所有使用者。

整段处理视频前先保存工程并提取帧。删除前请核对[序列清理范围](operators/job-files.md)，撤销历史、其他工程和备份可能仍依赖这些文件。

## 完整版独有

| 函数 | 返回方式 | 结果 |
| --- | --- | --- |
| `remove_background(target)`、`upscale(target)` | Job | 编辑后的原目标 |
| `convert_to_depth_plane(source)`、`convert_to_relief_plane(source)` | Job | 替换参考图的凹凸面或浮雕 |
| `convert_to_panorama(source)` | Job | 立体全景物体，同时设置场景 World |
| `ai_status()` | 同步 | 环境、模型及就绪状态字典 |
| `download_model(model)`、`download_required_models()` | Job | 单个模型键或本次下载的模型键列表 |
| `setup_ai_server(location=None, *, use_mirror=False)`、`unload_models()` | Operation | 在 `on_done(operation)` 中检查 `state` 和 `error` |

完整版的 `cutout` 还支持 `DEPTH_SOLID`、`DEPTH_SYMMETRY` 和 AI 法线。安装环境后，默认模型会单独下载。可用 `anyimage.ai_status()["ready"]` 检查默认模型是否就绪。详见 [BlendJob 与 Server](runtime.md)。
