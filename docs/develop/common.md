# Blender 公共能力

`src/anyimage/common/` 负责读写 Blender 图像、解析选区、准备推理输入和创建材质。多个物体共用一张图时，编辑目标决定了哪些物体会一起改变。

## 编辑目标与共享数据

以[移除背景](features/remove-bg.md)为例。物体 A 和 B 共用材质，材质中的纹理节点 T 和图片空物体 C 又共用同一张图。

```mermaid
flowchart TD
    A["物体 A"] --> M["共享材质"]
    B["物体 B"] --> M
    M --> T["图像纹理节点 T"]
    T --> I["Image"]
    C["Image Empty C"] --> I
```

以下三次调用都从图中的初始状态开始。

| 调用 | 受影响的物体 | 写回方式 |
| --- | --- | --- |
| `remove_bg(A)` | A | 为 A 复制材质，在副本上换图 |
| `remove_bg(T)` | A 和 B | 让共享材质里的 T 指向新图 |
| `remove_bg(C)` | C | 让 C 指向新图 |

`image_target.py` 中的 `ImageEditTarget.bind()` 从编辑器上下文取得目标，`from_source()` 接收 API 传入的物体或节点。

传入 A 时，`object_image_texture()` 从当前渲染器的材质输出沿连线回溯，优先取图像名含 `color` 的顶层纹理节点，其次按节点顺序选取。

### 等待期间的绑定

提交时，`ImageEditTarget` 绑定图片空物体或纹理节点。通过物体编辑贴图时，还会记录材质槽和节点标识，以便在材质副本中找到对应节点。

任务开始执行时读取目标当前使用的图片。同一目标的两个任务依次执行，第二个任务会读到第一个任务写回的结果。`ImageEditTarget.commit()` 在写回时确认目标仍可编辑。若推理期间给 T 换了图，结果仍会写回 T。

### 原地更新与撤销

`image.py` 的 `replace_image()` 对独占的 Image 原地更新内容，共享时才分配独立结果。原地更新会保留 Image 的身份，因此 `refresh_image_content()` 会主动通知[色彩匹配](features/color-match.md)释放对应的参考图缓存。打开工程、撤销或重做时清空全部参考图缓存。

需要手动记录撤销时，`prepare_image_undo()` 先保存尚未写入文件的像素，提交成功后再用 `push_edit_undo()` 记录操作。

## 像素坐标与选区

一幅 3×2 的图片，按画面从左到右、从上到下将六个像素记作 A 到 F。

```text
Image        image_pixels()      image_rgba()
A  B  C      D E F A B C         [0]  A B C
D  E  F                          [1]  D E F
```

`image_pixels()` 保留 Blender 从下往上的行序。`image_rgba()` 翻转行序，得到形状为 `(高, 宽, 4)` 的数组。`create_image_edit_result()` 写回时恢复 Blender 行序。

- 像素 B 的中心坐标为 `(1.5, 0.5)`，对应数组元素 `rgba[0, 1]`。
- 矩形的四条边按左、上、右、下排列，右边界和下边界为切片的终点。例如 `(1, 0, 3, 2)` 对应 `rgba[0:2, 1:3]`，包含 B、C、E、F。

[局部显隐](features/mask.md)和[立体裁切](features/cutout.md)共用这套坐标。界面的 `ImageGesture` 经 `viewport.py` 把屏幕路径投影到图片上，API 直接传像素坐标。`selection.py` 将 `SelectionPath` 光栅化为 `SelectionMask`，只保存局部矩形及其中每个像素的覆盖率。

预览时，`polygon.py` 将简单轮廓剖分成三角形，自交轮廓按非零环绕规则填充。画笔预览和提交共用圆形笔印与连接带的轮廓。

## 当前帧与整段序列

同一段视频在两个物体上可以有不同的播放偏移。因此 `animation.py` 的 `current_frame()` 接收持有图像的物体或节点。静图直接返回原 Image，视频和序列按各自的播放设置读取临时 Image。

批量处理时，`animation_source()` 记录工程路径、媒体路径、帧区间和播放设置。`save_frames()` 逐帧写出，在写入前和全部写完后各检查一次绑定与播放设置，最后一次性替换序列。文件布局见 [Job 产物](outputs.md)。

## 同一帧的三种颜色处理

### 编辑图像

`color_space.py` 将 8 位图像的 RGB 按 sRGB 解码，浮点图像直接使用 Linear Rec.709。Alpha 单独保留。对于已打包且未经修改的 8 位预乘图像，`image_pixels()` 在临时副本上将 Alpha 模式改成 `STRAIGHT`，读出全透明处保留的 RGB。

[透视校正](features/rectify.md)在 `projective_image.py` 中先预乘 Alpha 再做双线性采样，避免透明像素的颜色混入可见边缘。

### 送入模型

`image_input.py` 的 `prepare_ai_input()` 按需要裁剪和缩小识别图。RGB 用 Lanczos3，Alpha 单独用最近邻采样，全景的 Alpha 用 Box 滤波。HDR 识别图按线性亮度压缩高光后编码为 sRGB，原图仍保留完整亮度范围。

[移除背景](features/remove-bg.md)和[2倍高清](features/upscale.md)通过 `edit_inputs()` 管理输入。8 位序列直接传帧路径，静图和浮点序列用临时 NPY，文件保留到结果写回。

### 制作材质

`color_image.py` 按场景的 View Transform 选择 OCIO 逆变换。例如使用 AgX，颜色补偿为 0.3 时，8 位贴图取 70% 的 sRGB 解码结果和 30% 的 AgX 逆变换结果，在线性空间混合后写入半精度 EXR。关闭补偿时普通贴图可用 sRGB PNG，要求线性输出的面片仍写 EXR。

`material_highlight_threshold()` 用整张源图估计高光阈值，保留透明区域中的 RGB 参与统计。普通图比较四角和中心，全景比较下方与上方。

`material.py` 将颜色、Alpha 和法线接入 `O Texture to Layer`。`node.py` 从 `O_AnyImage.blend` 加载[节点资产](node-assets.md)。

## 从贴图到场景

- [转为面片](features/to-plane.md)用 `conversion.py` 把画面偏移计入物体矩阵。[转为凹凸面](features/to-depth-plane.md)还用 `depth_geometry.py` 根据图片尺寸、深度和相机内参换算网格尺度。
- [转为立体全景](features/to-panorama.md)和[转为世界环境](features/to-world.md)共用 `panorama.py` 的居中裁剪和 World 创建逻辑。
- [烘焙网格](features/bake-mesh.md)和全景贴图烘焙都借助 `bake.py` 在临时场景中调用 Cycles，退出时释放临时物体和场景。
