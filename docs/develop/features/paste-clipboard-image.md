# 粘贴剪贴板图像

从系统剪贴板读取图片，在 Blender 中新建图像空物体、纹理节点或画笔纹理，也可以替换已有的静态图像。整个操作在 Blender 主线程内同步完成。

`features/clipboard/clipboard.py` 负责读取系统数据。Windows 优先取 PNG，只有 DIB 时补上 BMP 文件头。macOS 通过 `osascript` 导出 PNG，Linux 依次尝试 `wl-paste` 和 `xclip`。剪贴板里没有图片时，Operator 返回 `PASS_THROUGH`，让 Blender 继续处理快捷键。

## 粘贴目标

`operators.py` 解析调用入口，`actions.py` 负责创建或替换。界面根据编辑器和选择确定目标，`paste_clipboard_image()` 则以传入的 `target` 为准。

| 上下文 | 新建 | 替换 |
| --- | --- | --- |
| 物体模式 | 在视图中放置 Image Empty | 只选中了一个带图像的 Image Empty |
| 节点编辑器 | 按节点树类型创建图像节点，World 使用环境纹理 | 只选中了一个已有图像的节点，图像输入由节点本身提供 |
| 雕刻或绘制 | 为活动画笔配置纹理 | 画笔已有图像纹理 |

剪贴板中只有一个视频文件时，物体模式或省略 `target` 的 API 调用会新建 Image Empty，引用原文件，从场景当前帧开始播放。

画笔纹理的颜色处理与材质贴图一致。`brush.py` 对 8 位图像调用 `create_material_color_image()` 应用场景颜色补偿，浮点图像保留原始颜色。

## 重复粘贴与共享图像

同一张截图可能已在 Blender 里被涂改。`clipboard_source()` 先按剪贴板字节的 SHA-256 查找已打包的 Image，再校验像素、尺寸、色彩空间和 Alpha 模式。内容仍与首次导入时一致，才复用该 Image。

替换时，独占图像原地更新，共享图像先复制给当前目标。画笔的 Texture 也可能被其他画笔或同一画笔的遮罩共用，这时连 Texture 一起复制。写入失败会恢复原有内容或引用。
