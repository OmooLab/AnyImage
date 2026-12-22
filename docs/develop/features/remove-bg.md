# 移除背景

移除背景将前景遮罩乘入原图 Alpha。比如原图边缘的半透明像素 Alpha 为 0.5，模型给出的前景权重为 0.8，输出 Alpha 就是 0.4。源图忽略 Alpha 时，直接采用遮罩值。

## 前景遮罩

界面和 Python API 都读取偏好设置中的 `background_model`。Server 将每帧的 RGB 图像缩放到 1024 × 1024，按所选模型生成遮罩，再用双线性插值将浮点遮罩还原到原图尺寸。

| 档位 | 模型键 | 推理方式 |
| --- | --- | --- |
| Base（默认） | `BIREFNET_LITE` | `onnx_birefnet.py` 按 ImageNet 均值和标准差归一化 RGB，直接使用 BiRefNet Lite 输出的前景概率 |
| Pro | `BEN3` | `onnx_ben3.py` 将 RGB 缩放到 `[0, 1]`，按 `scores` 从 `masks` 的三个候选遮罩中选出得分最高的一个 |

[模型工具](../development.md)从 `PramaLLC/BEN3` 获取官方 `ben3.onnx`，与包含 MIT 和 DINOv3 条款的 `LICENSE.txt` 一同发布到 R2 的 `ben3/` 目录。用户端按 `server/model_catalog.py` 中的文件大小和 SHA-256 [校验下载结果](ai-setup.md)。

## 编辑目标决定影响范围

`features/remove_bg.py` 中的 `RemoveBg` 和 `anyimage.remove_bg()` 在提交时通过 `ImageEditTarget` 绑定编辑目标。任务排到队首后读取目标当前的图像，完成后写回同一目标。推理期间即使给节点换图，结果仍会写回该节点。

- **Image Empty** 直接更新图片引用，并开启透明度显示。
- **带贴图的物体** 从活动材质的输出向上游查找纹理。若其他物体也在用这个材质，就为当前物体复制一份。网格也共享时，材质槽改为绑定在物体上。
- **图像纹理或环境纹理节点** 直接更新指定的节点，所有使用这个节点的物体或世界环境都会看到变化。

## 识别图与原图分开处理

`server/functions.py` 在送入模型的 RGB 副本里把全透明像素置黑，避免隐藏颜色干扰识别。合成结果时仍使用原图颜色。

静态图和 EXR 序列由 Server 返回浮点遮罩。静态图通过 `BackgroundInput` 保存推理前的像素，合成时使用这份副本。EXR 序列逐帧重读原图，保留 HDR 范围。预乘 Alpha 的浮点图还要按新的透明度重新预乘 RGB。

8 位序列的原帧已经在 Server 端解码。Server 直接在原帧副本上合成 Alpha，四舍五入到 8 位后返回 RGBA，省去 Blender 再解码整段序列的开销。
