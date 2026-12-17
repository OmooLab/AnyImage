# 剪贴板图片

`features/clipboard/operators.py` 中的 `PasteClipboardImage` 根据编辑器、模式和选择确定粘贴目标。`keymaps.py` 在 3D View 和 Node Editor 注册 **Ctrl+Shift+V**，macOS 使用 **Cmd+Shift+V**。

`anyimage.paste_clipboard_image()` 同步返回创建或修改的目标。省略目标时创建 Image Empty，传入节点树或 World 时新建纹理节点。传入已有图像的 Empty、图像节点或活动画笔时只修改指定目标。粘贴视频文件会创建引用原路径的 Image Empty。

```mermaid
flowchart TD
    A[读取剪贴板图片] --> B[复用或载入图像]
    B --> C{当前上下文存在唯一可替换目标？}
    C -- 是 --> D[替换该目标的图像内容]
    C -- 否 --> E{当前编辑器与模式}
    E --> F[物体模式创建 Image Empty]
    E --> G[节点编辑器创建 Image 节点]
    E --> H[雕刻或绘制模式配置画笔 Texture]
```

`clipboard.py` 处理平台差异。Windows 依次尝试 PNG、DIBV5 和 DIB，将 DIB 补成 BMP。macOS 通过 `osascript` 导出 PNG，Linux 依次尝试 `wl-paste` 和 `xclip`。输出统一为图片字节和扩展名。剪贴板没有可用图像时 Operator 返回 `PASS_THROUGH`。

`actions.py` 根据图片字节的 SHA-256 查找缓存，并校验当前像素与颜色解释。可复用时使用已有 Packed Image，否则加载并打包新图像。

物体模式下，Image Empty 放在鼠标对应的视图位置。Node Editor 根据节点树类型创建图像节点，World 使用 Environment Texture。雕刻、纹理绘制和顶点绘制模式将图像配置到当前画笔的 Texture。新建和替换画笔纹理时，8 位图像通过 `create_material_color_image()` 应用与模型贴图相同的颜色补偿，浮点图像沿用原始颜色。

若唯一选中的 Image Empty、图像节点或活动画笔已有可编辑静态图像，粘贴会替换该目标。共享图像为当前目标创建独立结果，独占图像原地更新。失败时恢复原内容与引用。
