# 2倍高清

`features/upscale.py` 中的 `UpscaleImage` 和 `anyimage.upscale(target)` 共用 `upscale_job()`，将每帧宽高各放大 2 倍。目标选择和共享材质处理与[移除背景](remove-background.md)一致。API 返回 Job，结果是传入的物体或纹理节点。

源图长边必须小于**处理分辨率上限**。静态图支持 8 位和 16 位 SDR，以及 Linear Rec.709 HDR。序列支持 8 位 sRGB 和 Linear Rec.709 EXR。视频需先提取帧。线性 HDR 输入逐帧记录颜色范围，推理后还原。结果沿用源图的颜色空间和 Alpha 模式。

```mermaid
flowchart TD
    A[检查源图尺寸并冻结模型设置] --> B[准备静态像素或选定帧区间]
    B --> C[upscale_image 一次任务逐帧处理]
    C --> D[分块执行 4× RGB 推理]
    D --> E[统一缩放为源图 2×]
    E --> F[原 Alpha 独立 Lanczos 缩放]
    F --> G[ImageEditTarget 应用结果并提交 Undo]
```

Blender 在提交前检查输入尺寸。`server/jobs.py` 处理最终尺寸与 Alpha，`server/models/onnx_upscale.py` 执行 Real-ESRGAN 与 HAT 模型。`ModelManager` 管理 Session，遇到推理资源错误时清理缓存。
