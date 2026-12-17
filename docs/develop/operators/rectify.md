# 透视校正

`features/rectify.py` 中的 `RectifyImagePerspective` 将图片内的四角区域校正为矩形。`tools.py` 定义对应的 `RectifyTool`。

`anyimage.rectify(source, points)` 接收图像中的四个角点，省略 `aspect_ratio` 时根据四边形估算宽高比。界面和 API 共用 `_apply_rectify()` 校正当前帧。API 同步返回原 Image Empty。

```mermaid
flowchart TD
    A[点选四角] --> B[规范为凸 Quad 并检查图片交叠]
    B --> C[512×512 预览与宽高比调整]
    C --> D[按像素密度和输出上限确定尺寸]
    D --> E[分块 Homography 与预乘 Alpha 插值]
    E --> F[按可见 Alpha 裁剪]
    F --> G[映射 placement bounds 并替换 Packed Image]
```

四角允许任意点击顺序，退化或非凸输入在提交前校验。预览和输出通过 `common/color_space.py` 转到线性颜色，像素重采样复用 `common/projective_image.py`。预览保留原生对象、Image 引用和内容签名，确认时校验绑定、像素与颜色解释，支持对象重命名。输出最长边上限 8192，总像素上限 16,777,216。

`replace_image()` 根据校正区域的 placement bounds 调整画框，保留源 Image 名称、对象身份和共享引用语义。
