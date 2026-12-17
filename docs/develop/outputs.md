# Job 产物

Server 把推理结果写到存储根目录的 `jobs/` 下。Blender 读取这些文件，把静态贴图打包进工程，把序列写到 `.blend` 旁的 `AnyImage/` 目录。

例如，给 8 位 PNG 序列 `bird` 的第 21 到 23 帧移除背景。使用默认存储位置时，任务文件和工程文件分别保存在以下目录。

```text
~/.anyimage/               project/
└── jobs/                  ├── shot.blend
    └── <job_id>/          └── AnyImage/
        ├── job.log            └── bird_removebg/
        └── rgba.npy               ├── frame.0021.png
                                   ├── frame.0022.png
                                   └── frame.0023.png
```

Server 函数 `remove_bg` 返回 `{"rgba": "rgba.npy"}`。Blender 收到 `JobResult`，用 `result.file("rgba")` 解析出任务目录内的绝对路径，再逐帧写出 PNG。工程引用右侧的序列，清理左侧的任务目录后仍能播放。

## 图像数组

`server/media.py` 用首帧的形状和数据类型写入 NPY 文件头，随后逐帧追加像素。`common/ai.py` 中的 `load_result_frames()` 校验帧数，多帧时以只读内存映射打开文件。这样两端都可以逐帧处理长序列。

| Server 函数 | 结果文件 | 数组形状 | 像素内容 |
| --- | --- | --- | --- |
| `remove_bg` | `alpha.npy` | N × H × W | 静图、EXR 序列的 `float32` 遮罩，由 Blender 与原图合成 |
| `remove_bg` | `rgba.npy` | N × H × W × 4 | 8 位序列的 `uint8` RGBA，已应用遮罩 |
| `upscale_image` | `upscale.npy` | N × 2H × 2W × 4 | 放大后的 RGBA，按输入精度保存为 `uint8` 或 `float32` |

N 为帧数，H、W 为输入高度和宽度。静图也保留帧维度。例如一张 1920 × 1080 图片移除背景后，遮罩数组的形状为 `(1, 1080, 1920)`。

## 深度与法线

`result.file("depth")` 指向浮点贴图 `depth.exr`。同名文件有两种编码，取决于生成它的 Server 函数。

| 来源 | RGB | Alpha |
| --- | --- | --- |
| `generate_depth_plane_geometry`、`generate_cutout_artifacts` | 相机空间的 X、Y、Z | 原图 Alpha × 模型有效性 |
| `generate_panorama_geometry` | 三个通道都保存到全景中心的径向距离 | 原图 Alpha × 多视图融合有效性 |

透视深度还附带一份 3×3 相机内参矩阵，直接取自 `result.value["intrinsics"]`。焦距和主点坐标都以**深度图像素**为单位。材质颜色由 Blender 从原图单独生成，分辨率可能与深度图不同。

`common/depth_geometry.py` 按 Non-Color 和 `CHANNEL_PACKED` 载入深度图，使 Alpha 独立于三维坐标。法线也按 Non-Color 读取。

- `object_normal` 对应 `object-normal.png`，保存凹凸面、立体裁切和立体全景的对象空间法线。立体裁切只请求法线时，Server 仅输出这张贴图。[立体全景](features/to-panorama.md)还在 Alpha 中保存地形法线的烘焙权重。
- `tangent_normal` 对应 `tangent-normal.png`，保存浮雕的切线空间法线。

## 工程序列

`common/animation.py` 的 `sequence_output()` 为每次输出单独建目录。[提取帧](features/extract-frames.md)直接使用素材名。移除背景、2倍高清、色彩匹配、转为面片和重设画框分别追加 `_removebg`、`_upscale`、`_match`、`_plane` 和 `_frame`。重复处理示例中的原序列会创建 `bird_removebg.001/`。

写入第一帧前先创建 `.writing` 标记，清理序列时会跳过这个目录。全部帧写完并提交到 Blender 后移除标记。失败或取消时，清理本次写出的帧、标记和目录。

文件沿用素材帧号，编号至少四位。上例保留场景中的 Start，按首帧编号减一设置 Offset 为 20，Frames 为 3，开启循环和自动刷新。

## Job 文件清理

完整版「危险操作」面板中的「清理任务文件」由 BlendJob 注册，Operator 为 `anyimage.clear_job_files`。

1. Server 空闲时，Runtime 请求清理预览，显示 `jobs/` 下可清理的任务数量和总大小。
2. 确认后，Runtime 核对 Server 实例，Server 重新检查预览清单中的目录，连同产物和日志一起删除。预览后新建的任务和包含符号链接或目录联接的任务目录会保留。

工程序列有独立的[清理规则](features/clean-unused-sequences.md)，依据当前工程对帧文件的引用判断。
