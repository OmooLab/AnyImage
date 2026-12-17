# 局部显隐 Alpha 编辑

`features/mask.py` 定义 `EditImageAlpha`，使用 `common/image_gesture.py` 的 `ImageGesture` 管理**套索**、**画笔**与**折线**。`tools.py` 定义对应的 `MaskTool`。

`anyimage.mask(source, points)` 直接接收图像像素坐标组成的多边形，省略 `mode` 时沿用场景设置。界面和 API 共用 `apply_mask()` 编辑当前帧。API 同步返回原 Image Empty。

```mermaid
flowchart TD
    A[冻结 Scene 的 Gesture、Mode、Radius] --> B[屏幕手势与 Overlay]
    B --> C[完成后投影并生成覆盖 M]
    C --> D[读取源 RGBA]
    D --> E[按模式计算 Alpha]
    E --> F[保留 RGB 和源画布尺寸]
    F --> G[替换 Packed Image 并提交一个 Undo]
```

| 模式 | 源 Alpha A 与覆盖 M 的结果 |
| --- | --- |
| **设定** | `A × M` |
| **扩展** | `max(A, M)` |
| **减去** | `A × (1 − M)` |

**画笔**拖动时预览圆形印记与连接条的并集，释放时一次生成图片覆盖。**折线**使用逐点路径，至少三个点后通过闭合圈、双击或 Enter 完成，Backspace 删除末点。

结果保留 Empty 的身份、矩阵、显示尺寸和偏移。全透明结果有效，取消或切换工具会清理预览。源图像有其他使用者时，只为当前目标创建独立结果。
