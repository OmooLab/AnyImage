# 移除背景

`RemoveImageBackground` 从 Image Empty、Any Image 图片 Mesh 或当前 Shader Image Texture 读取像素，提交去背景任务，并在 Blender 中应用结果。

```mermaid
flowchart TD
    A[ImageEditTarget 取得编辑目标] --> B[准备图像输入]
    B --> C[调用 remove_background]
    C --> D[所选背景模型生成前景 Alpha]
    D -->|8 位序列| E[Server 合成 Alpha 并写出 rgba.npy]
    D -->|静态图或 EXR 序列| F[Server 写出 alpha.npy]
    F --> G[Blender 将遮罩乘入源 Alpha]
    E --> H[校验目标绑定并提交结果与 Undo]
    G --> H
```

`server/jobs.py` 调用 BiRefNet 或 BEN2 逐帧生成前景遮罩，仅在模型输入中清除全透明区域的 RGB。

- 8 位序列设置 `return_rgba=True`。Server 复用推理时读取的原帧，保留 RGB，将遮罩乘入原 Alpha 后四舍五入到 8 位。
- 静态图由 `BackgroundInput` 保留提交时的像素和颜色设置，EXR 序列逐帧读取原始浮点颜色。两者都由 Blender 调用 `masked_rgba()` 应用浮点遮罩。

静态图通过 `ImageEditTarget.commit()` 提交，序列通过 `animation.save_frames()` 写出并提交。结果启用透明度，Image Empty 同时开启 Alpha 显示。视频提帧和去背景各有独立的 Undo 记录。
