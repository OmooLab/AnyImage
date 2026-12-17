# Paste Clipboard Image · 剪贴板粘贴

用户要把剪贴板里的素材带入场景时，用 `anyimage.paste_clipboard_image()` 新建 Image Empty。可传 `location=(x, y, z)` 指定位置。视频文件会链接到原路径，保留源文件。

- 替换静图用 `anyimage.paste_clipboard_image(target)`。传已有图片的 Image Empty、图像节点或当前绘画笔刷。
- 新建节点用 `anyimage.paste_clipboard_image(tree, location=(x, y))`。传节点树创建图像节点，传启用节点的 World 创建环境纹理节点。

任务返回新建或修改的对象、节点或笔刷。
