## Why

用户已在 Blender 的 Image Empty 上选好了视频或序列的播放片段，希望直接去背景、放大或转为平面。当前静态图流程会拒绝这些输入，手动拆帧再导入容易丢失时间位置与透明度。

## What Changes

- Remove Background 和 Upscale 沿用现有 Empty 与材质纹理入口。一次操作提交一个任务，按使用者的播放范围逐帧生成外部 PNG 序列，全部成功后一次替换。
- Convert to Plane 直接让材质播放原媒体，继承使用者的时间设置。完整版与 Lite 共用该路径。
- 输出按实际提取的素材帧编号，保留 Start 并开启 Cyclic。独占 Image 原位更新，共享时仅为当前目标创建独立结果。
- 首期 AI 面向可从磁盘读取的普通 SDR 视频和编号序列。Match Color、Depth Plane、Cutout 留待后续。

## Capabilities

### New Capabilities

- `animated-image-processing` 定义取帧、逐帧处理、交付和失败行为。

### Modified Capabilities

- `material-color-images` 允许 Plane 使用独立的外部动态颜色图。
- `empty-image-edit-isolation` 静态图和动图共用引用隔离规则。
- `texture-node-image-actions` 明确动图纹理提交后的身份和播放设置。
- `object-image-actions` 允许转平面后继续处理动态 Color，隔离共享材质。

## Impact

涉及图片目标解析、两个 AI Operator 与对应后端 Job、媒体读取、Plane 材质和相关菜单。视频由 Blender 原生解码，Lite 和完整版共享读帧能力，Server 一次处理整段编号序列。处理视频或序列前须保存工程，结果写入 `//AnyImage/`。静态图和动图统一使用 NPY 返回蒙版和放大结果。
