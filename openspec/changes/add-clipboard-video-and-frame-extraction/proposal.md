## Why

用户希望录屏后直接在 Blender 中播放视频，并能将选好的片段保存为独立序列，供后续编辑。Windows 截图工具提供的文件位于临时目录，原文件被清理后直接引用会失效。

## What Changes

- 在 3D View 对象模式用现有粘贴快捷键从 Windows、macOS 和 Linux 剪贴板读取本地视频，按原路径新建 Image Empty。视频不复制、不移动、不打包。
- 仅为 MOVIE 类型的 Image Empty 提供 Extract Frames（提取帧）。复用 Remove Background 的视频预处理，按播放范围输出原色 PNG 序列至工程的 `//AnyImage/`，完成后切换当前 Empty。
- 完整版和 Lite 均可本地执行，粘贴可在未保存工程使用，提取前须保存工程。

## Capabilities

### New Capabilities

- `movie-frame-extraction` 定义视频 Empty 的取帧、保存与切换行为。

### Modified Capabilities

- `clipboard-image-shortcut` 增加本地视频识别与原路径粘贴，明确快捷键放行条件。

## Impact

涉及剪贴板读取、对象菜单、两版注册与翻译、动态媒体公共函数及测试。依赖工作区中 add-animated-image-support 的取帧和序列交付逻辑。
