## RENAMED Requirements

- FROM: `### Requirement: Plane accepts static images only`
- TO: `### Requirement: Plane accepts static and animated images`

## MODIFIED Requirements

### Requirement: Every material owns an isolated color image

每次从静态图生成材质 SHALL 使用独立 Color Image 和独立临时颜色文件路径，以源图基名、`_color` 及实际文件后缀命名并打包。原 Image 的内容和解释设置 SHALL 保持不变，材质 Color SHALL 不携带剪贴板原图缓存身份。

#### Scenario: Source users vary

- **WHEN** 原图没有其他用户，或被其他 Empty、材质或笔刷引用
- **THEN** 新材质 SHALL 使用独立颜色图，原图的引用、像素、名称、路径、颜色空间及 Alpha 模式 SHALL 保持原值

#### Scenario: Original file is imported after material painting

- **WHEN** 转换后修改材质颜色图，再次按原文件路径导入图片，包括原 Image 已移除的情况
- **THEN** 导入 SHALL 不命中材质颜色图，不带入该颜色图的材质设置和绘制像素

### Requirement: Plane accepts static and animated images

Convert to Plane SHALL 在完整版与 Lite 支持静态图和可读的外部 MOVIE、SEQUENCE。动图 SHALL 使用独立 Color Image 引用原媒体，保留原图解释和其他用户，沿用整图几何与材质流程。

#### Scenario: Animated source is selected
- **WHEN** 用户转换 Start 4、Offset 70、Frames 24 且循环播放的视频 Empty
- **THEN** Color 纹理沿用这四项设置并开启自动刷新，时间线第 4 帧播放源第 71 帧，无需 AI 或导出序列

#### Scenario: A sequence is converted
- **WHEN** 用户转换一帧或多帧的外部序列并保存重开
- **THEN** 平面保持原显示边界、帧路径和播放位置，修改材质颜色解释不会影响源 Image
