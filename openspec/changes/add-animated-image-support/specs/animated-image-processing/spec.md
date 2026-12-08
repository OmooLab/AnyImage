## ADDED Requirements

### Requirement: The image user selects the source interval

Remove Background 和 Upscale SHALL 按操作发起者的 Image User 选择源帧。帧数取有效 Frames 与源跨度中较小者，未设置正帧数时取完整跨度。首帧取 Offset 加一，限制在可容纳整段的源区间内。Start 控制时间线位置，输出编号沿用实际提取的素材帧号。

#### Scenario: Two owners select different frames
- **WHEN** 97 帧视频的两个使用者分别设置 Offset 70 和 90，Frames 均为 24，场景预览仅覆盖 10 帧
- **THEN** 两次操作分别处理 71–94 和 74–97，各输出 24 帧，不移动时间线

#### Scenario: A negative offset or a long duration is requested
- **WHEN** 97 帧视频 Offset 为负，Frames 为 120
- **THEN** 只处理 1–97，循环设置不增加工作量

#### Scenario: Playback starts at frame 76
- **WHEN** 时间线位于第 76 帧，Start 76、Offset 20、Frames 2 的去背景结果完成替换
- **THEN** 系统 SHALL 保持 Start 76 和 Offset 20，开启 Cyclic，第 75、76、77、78 帧依次显示 alpha.0022.png、alpha.0021.png、alpha.0022.png、alpha.0021.png

#### Scenario: A sequence starts at a high number
- **WHEN** 序列编号 1001–1050，Offset 1005，Frames 1
- **THEN** 只处理 1006，输出仍为单帧 SEQUENCE

### Requirement: One job processes the selected frames

系统 SHALL 对现有 Empty、材质 Image Texture 和标记对象 Color 入口的普通外部 SDR 动图按序执行一次可取消的 Job，逐帧报告进度，返回单个 `alpha.npy` 或 `upscale.npy`，由 Blender 输出以 alpha 或 upscale 命名的 RGBA 序列。系统 SHALL 保留 Start，开启 Cyclic，以实际提取的首帧为首编号，Offset 为首编号减一。内存中的像素帧数 SHALL 有固定上限。

#### Scenario: A movie is prepared for inference
- **WHEN** 用户选定视频片段并发起 AI 处理
- **THEN** Blender SHALL 通过与 Lite 共享的原生解码功能逐帧准备临时 PNG，在底部状态栏显示准备进度，保持原始 Image 和时间线不变，完成后一次提交整个序列
- **AND** 准备期间按 Esc SHALL 清理已写入的临时帧并取消提交，已提交任务结束时 SHALL 释放临时输入

#### Scenario: A numbered sequence is available
- **WHEN** 输入已是磁盘上的编号序列
- **THEN** 系统 SHALL 直接提交所选编号范围，Server 使用与视频解码结果相同的序列处理流程

#### Scenario: Background removal preserves transparency
- **WHEN** 输入帧原 Alpha 为 0.5，模型遮罩为 0.4
- **THEN** 结果在 PNG 量化精度内为 0.2，保留原始 RGB 和尺寸

#### Scenario: Upscale follows background removal
- **WHEN** 用户对符合现有尺寸限制的去背景序列执行 Upscale
- **THEN** 使用同一播放区间，每帧宽高各翻倍，Alpha 与 RGB 对齐，保留前一次结果文件

#### Scenario: Invalid input or missing frame
- **WHEN** 源为浮点动图、播放参数受驱动、所需帧缺失、尺寸变化或解码失败
- **THEN** 明确报告原因和可确定的出错帧，保持目标不变，不用相邻帧补位

### Requirement: Sequence output follows project save state

系统 SHALL 在动图处理前确认工程已保存，并在任务提交时确定工程输出目录，完整校验后在主线程一次提交。撤销和重做 SHALL 保留结果文件。

#### Scenario: The project is unsaved at submission
- **WHEN** 用户在未保存工程中对视频或图像序列执行移除背景或放大
- **THEN** 提示先保存工程，停止预处理和任务提交

#### Scenario: The project is saved at submission
- **WHEN** 用户在已保存工程中发起处理
- **THEN** 系统在 `//AnyImage/` 下使用独立子目录并以相对路径引用结果，目录不可写时报告错误并保留原目标

#### Scenario: The job is interrupted or stale
- **WHEN** 用户取消、磁盘写满、绑定或播放参数改变、提交失败
- **THEN** 保留用户当前状态，回滚本次部分改动，停止写入后仅清理本次未交付文件

#### Scenario: A saved project is reopened
- **WHEN** 已保存工程完成处理，清理 Job 后连同相对结果目录迁移并重开
- **THEN** 首帧、中间帧和末帧均可播放，时间位置正确
