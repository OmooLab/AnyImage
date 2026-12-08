# 2倍高清

`operators/upscale.py` 从 Image Empty、Any Image 图片 Mesh 或当前 Shader Image Texture 读取静态图、视频或编号序列，将每帧的宽高各放大 2 倍。源图长边必须小于**处理分辨率上限**。静态图支持 8 位和 16 位 SDR，以及 Linear Rec.709 HDR。动图支持 8 位 sRGB 视频和序列，以及 Linear Rec.709 EXR 序列。线性 HDR 输入逐帧记录颜色范围，推理后还原。结果沿用源图的颜色空间和 Alpha 模式。Non-Color 输入沿用数据颜色空间。

```mermaid
flowchart TD
    A[检查源图尺寸并冻结模型设置] --> B[准备静态像素或选定帧区间]
    B --> C[upscale_image 一次任务逐帧处理]
    C --> D[分块执行 4× RGB 推理]
    D --> E[统一缩放为源图 2×]
    E --> F[原 Alpha 独立 Lanczos 缩放]
    F --> G[ImageEditTarget 应用结果并提交 Undo]
```

`server/jobs/upscale.py` 处理输入上限、最终尺寸与 Alpha，`server/models/onnx_upscale.py` 执行 Real-ESRGAN 与 HAT 模型。ModelManager 管理 Session；Provider 资源错误会释放当前 Session 并返回处理建议。
