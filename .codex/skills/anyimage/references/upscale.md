# Upscale · 2 倍放大

贴图在目标镜头下明显模糊时，用 `anyimage.upscale(target)` 将宽、高各放大两倍，结果写回并返回原目标。

输入长边须小于偏好设置里的 Maximum AI Input Size。只需要一小块细节时，先用 [Frame](frame.md) 裁出范围。HDR 输入使用 Linear Rec.709。

按最终显示尺寸检查文字、细线和透明边缘。
