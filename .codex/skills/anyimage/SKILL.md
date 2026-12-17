---
name: anyimage
description: 在 Blender 中使用 Any Image 插件处理图片、贴图和视频序列，从参考图建模、布置全景或调整已有模型。也适用于管理插件的 AI 环境和模型。
---

# Any Image

先看素材和目标镜头，只读本次需要的功能页。固定机位优先还原画面，移动镜头检查视差和遮挡，环绕展示要补侧背面。需要独立运动的部件分开建模。

## 按目标选择功能

| 目标 | 功能 |
|---|---|
| 准备素材 | [剪贴板粘贴](references/paste-clipboard-image.md) · [视频抽帧](references/extract-frames.md) · [裁框与合图](references/frame.md) · [透视校正](references/rectify.md) |
| 处理细节 | [去背景](references/remove-background.md) · [局部显隐](references/mask.md) · [2 倍放大](references/upscale.md) |
| 统一色调 | [设置色彩参考](references/set-color-reference.md) · [匹配参考图色彩](references/match-color-reference.md) |
| 从图片建模 | [Cutout 立体裁切](references/cutout.md) · [整图面片](references/convert-to-plane.md) · [透视凹凸面](references/convert-to-depth-plane.md) · [平底浮雕](references/convert-to-relief-plane.md) · [烘焙网格](references/bake-mesh.md) |
| 布置环境 | [世界环境](references/convert-to-world.md) · [立体全景](references/convert-to-panorama.md) |
| 融合渲染接缝 | [新建融合组](references/create-seamless-group.md) · [调整组成员](references/set-seamless-group.md) |
| 管理序列文件 | [查看未使用的序列](references/unused-sequences.md) · [清理序列](references/clean-unused-sequences.md) |
| 管理 AI | [检查状态](references/ai-status.md) · [设置服务器](references/setup-ai-server.md) · [补齐默认模型](references/download-required-models.md) · [下载指定模型](references/download-model.md) · [释放模型内存](references/unload-models.md) |

## 通用约定

- `anyimage` 指 Blender 中已启用的扩展模块。去背景、超分、深度建模和 AI 管理需要完整版。
- `source` 是 Image Empty。选区坐标以图片左上角为原点，单位为像素。
- 去背景、放大、抽帧和调色的 `target` 可传 Image Empty、带贴图的物体或着色器中的图像纹理、环境纹理节点。只改一个物体时传物体，直接改节点会影响所有共用者。
- 图片编辑会写回目标，`convert_to_*` 会替换源物体。需要保留原素材或尝试多种方案时，先复制再处理。
- 整段视频先保存工程并抽帧。只取一帧建模时，先停在目标帧。
- 编辑和建模返回 Job。后台用 `job.wait()` 取结果。交互模式传 `on_done`，在回调里确认 `job.state == "succeeded"` 后用 `job.result` 继续，失败时查看 `job.error`。
- 创建贴图前核对 View Transform，新场景优先 AgX，已有工程沿用原设置。偏色时先在中性光下检查 Look 和 Color Compensation。
- 按实际镜头检查结果，交付时说明推测补全的区域和仍可见的缺陷。
