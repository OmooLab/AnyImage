# 移除背景

`RemoveImageBackground` 从 Image Empty、Any Image 图片 Mesh 或当前 Shader Image Texture 读取像素，提交去背景任务，并在 Blender 中应用结果。

```mermaid
flowchart TD
    A[ImageEditTarget 取得编辑目标] --> B[准备图像输入]
    B --> C[调用 remove_background]
    C --> D[所选背景模型生成前景 Alpha]
    D --> E[写出 alpha.npy]
    E --> F[确认目标仍绑定原 Image，将每帧遮罩乘入源 Alpha]
    F --> H[提交结果与 Undo]
```

`server/jobs.py` 调用 BiRefNet 或 BEN2 生成前景遮罩。静态图和动图共用单帧推理，模型输入会清除全透明区域的 RGB。`operators/remove_background.py` 的 `BackgroundInput` 保留静态图的 RGBA 和颜色解释，HDR 结果保留浮点 RGB。动图逐帧读取原始颜色和遮罩，与静态图共用 `masked_rgba()`。结果启用透明度，Image Empty 同时开启 Alpha 显示。静态图通过 `ImageEditTarget.commit()` 提交，序列由 `ImageEditJob.save_frames()` 逐帧写出，再经 `commit_sequence()` 提交。视频提帧和去背景各有独立的 Undo 记录。
