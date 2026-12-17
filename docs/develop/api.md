# Python API

Python API 让脚本直接指定要处理的物体、节点或选区。界面从鼠标、编辑器和当前选择里取得这些信息。两者在功能模块里共用计算和写回逻辑。

## 公开函数的来源

以[局部显隐](features/mask.md)为例。`features/mask.py` 同时定义了 Blender 的 Operator 类 `Mask` 和脚本函数 `mask`。两者各有一个公开入口。

```python
# api.py
from .features.mask import mask

# __init__.py
from .api import *
```

`api.py` 的 `__all__` 决定哪些函数出现在插件顶层。`anyimage.mask` 就是功能模块里的原函数，签名和文档字符串也来自同一处。`bpy.ops.anyimage.mask` 则由 Blender 注册 `Mask` 类时生成。

## 界面和脚本共用选区处理

```mermaid
flowchart TD
    ui["Mask 工具"] --> gesture["屏幕笔迹投影到图片"]
    api["anyimage.mask"] --> polygon["原图像素坐标组成多边形"]
    gesture --> selection["SelectionMask 保存范围和覆盖率"]
    polygon --> selection
    selection --> apply["apply_mask 修改 Alpha 并提交图像"]
```

画笔半径以屏幕像素为单位，只在生成笔迹轮廓时使用。脚本直接提供图片上的轮廓。省略 `mode` 时，函数读取当前场景的工具设置。

编辑目标也有类似的区别。传给 `remove_bg` 的目标可以是物体，也可以是纹理节点。传物体时，写回逻辑会隔离共享材质。传节点时，所有使用该节点的物体都能看到更新。具体引用关系见 [Blender 公共能力](common.md)。

## 两个版本的接口

打包时，`tools/editions.py` 选择当前版本的入口文件。以[立体裁切](features/cutout.md)为例，两个版本都公开 `anyimage.cutout`，各自的函数签名直接表达本版能力。

| 立体裁切 | 完整版 | Lite |
| --- | --- | --- |
| 导出清单 | `api.py` | `api.lite.py` |
| 函数定义 | `features/cutout/ai_operators.py` | `features/cutout/operators.py` |
| 形状 | 面片、体块、凹凸体块、对称凹凸 | 面片、体块 |
| 法线贴图 | 面片和体块可选，深度形状自动生成 | 采用网格法线 |

两版都用 `prepare_cutout()` 解析选区和工具参数。本地形状交给 `create_local_cutout()`，需要推理时由完整版调用 `create_ai_cutout()`。最终都用 `create_cutout_shape()` 建立物体。

## 返回值与完成时机

| 返回值 | 确定完成的时机 | 典型接口 |
| --- | --- | --- |
| Blender 数据或普通 Python 值 | 函数返回时已完成 | `mask`、`bake_mesh`、`unused_sequences` |
| Job | 生成器结束，返回值写入 `job.result` | `frame`、`cutout`、`remove_bg` |
| Operation | Server 管理操作结束，状态记录在 `state` 和 `error` | `setup_ai_server`、`unload_models` |

`cutout` 在 Lite 中可以一次执行完，返回的仍是已完成的 Job。**回调可能先于函数返回。** `on_done` 应直接读取传入的任务对象，此时调用方用于接收返回值的变量可能还没赋值。

所有涉及 Blender 数据的调用都在主线程执行。交互界面由定时器推进 Job，后台脚本可用 `job.wait()` 等待结果。任务失败、取消和回调处理见 [BlendJob 与 Server](runtime.md)。
