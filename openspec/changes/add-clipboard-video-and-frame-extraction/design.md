## Context

实测 Windows 录屏提供 CF_HDROP。Blender 4.5.3 识别样本为 65 帧 MOVIE，Empty 默认时长为 100。现有静态粘贴会打包，SequenceEdit.prepare_frames 为 AI 创建从 1 开始编号的临时 PNG，正式交付按素材帧号命名。

## Goals / Non-Goals

**Goals:** 直接引用视频，按需将当前播放片段转为可独立重开的工程序列。

**Non-Goals:** 批量导入、网络下载、虚拟文件流、音频导出和 AI 推理。

## Decisions

1. 仅在对象模式执行粘贴时读取文件列表。Windows 用 CF_HDROP 和 DragQueryFileW，macOS 沿用 osascript 读取 NSPasteboard 文件 URL，Linux 沿用 wl-paste 或 xclip 读取 text/uri-list，兼顾 GNOME copied-files。解析本地 URI 时处理转义、注释及复制标记。只接受单个本地文件，按项目视频扩展名筛选并用 Blender 解码确认。
2. 视频优先于缩略图。独立加载并验证 MOVIE、尺寸与时长，复用 add_reference_image 的放置和选择，绕开静态缓存、替换与 pack。失败释放本次创建的数据。成功提示使用外部原文件。
3. 两版对象菜单和 ExtractFrames.poll 使用相同目标判定。复用 animation_input、movie_frames 和 byte_pixels，提取共用的逐帧 PNG 写入逻辑。AI 保持临时编号，独立操作直接写入 create_sequence_directory 创建的 `//AnyImage/<素材名>-frames-<唯一标识>/`，由 sequence_filename 生成 frames.0001.png 等文件名。检查 Lite 打包清单，公共路径仅依赖两版可用模块。
4. 主线程逐帧处理，显示进度并支持取消。提交前复核工程路径、目标绑定与播放快照，复用 result_playback 和目标隔离逻辑。序列使用相对路径，保留 Start，Offset 为实际起始素材帧减一，Frames 为实际数量，开启循环与自动刷新。撤销恢复引用，保留成功交付的文件供重做。

## Risks / Trade-offs

- 系统清理录屏会使原引用失效。提示用户在源文件可读时执行提取。
- 长视频占用磁盘且耗时。逐帧释放缓冲，失败仅清理本次未提交目录。
- 动态媒体变更仍在工作区，实施时先核对公共函数及 Lite 依赖。
