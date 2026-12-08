## ADDED Requirements

### Requirement: Paste a local movie as an Image Empty

两版在 3D View 对象模式 MUST 通过现有图片粘贴快捷键优先读取单个本地视频文件，按原路径创建新的 Image Empty，禁止复制、移动、改写或打包视频。

#### Scenario: Paste a recording with a thumbnail
- **WHEN** Windows 文件列表、macOS 文件 URL 或 Linux 文件 URI 列表提供一个可读视频，且同时提供缩略图
- **THEN** 即使工程未保存或已选中 Empty，也在粘贴位置新建视频 Empty，保留已有对象，提示依赖原文件

#### Scenario: Initialize playback
- **WHEN** 在场景第 20 帧粘贴 65 帧视频
- **THEN** Start 为 20，Offset 为 0，Frames 为 65，开启循环和自动刷新，场景帧率和范围保持原值

#### Scenario: Invalid movie
- **WHEN** 已识别的视频路径失效或解码失败
- **THEN** 报告错误并清理本次新建数据，避免误贴缩略图

#### Scenario: Preserve image handling
- **WHEN** 没有单个视频候选或当前为节点、画笔上下文
- **THEN** 沿用原有图片处理规则，不创建视频 Empty

## MODIFIED Requirements

### Requirement: Image paste does not track native copy state

系统 MUST 在专用快捷键触发时直接读取系统剪贴板，禁止跟踪原生复制、保存复制 token 或依赖剪贴板变更序列判断类型。

#### Scenario: Paste across Blender instances
- **WHEN** 用户在一个 Blender 实例复制对象或节点，在另一个实例按原生 Ctrl/Cmd+V
- **THEN** AnyImage 不参与复制状态判断或粘贴处理

#### Scenario: Dedicated shortcut has no image
- **WHEN** 剪贴板没有当前上下文可处理的图片或视频候选
- **THEN** 返回 PASS_THROUGH 且不创建 Blender 数据
