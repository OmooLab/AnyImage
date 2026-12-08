## ADDED Requirements

### Requirement: Extract Frames is exclusive to movie empties

完整版和 Lite MUST 仅在对象模式对源类型为 MOVIE 的 Image Empty 提供 Extract Frames，直接调用与菜单限制一致。

#### Scenario: Existing movie
- **WHEN** 用户选中手动导入或粘贴的视频 Empty
- **THEN** 可在对象菜单执行提取帧，无需 AI 服务

#### Scenario: Other sources
- **WHEN** 目标为静态图、序列帧 Empty、材质或纹理节点
- **THEN** 隐藏该操作并拒绝直接执行

### Requirement: Persist the selected movie range

系统 MUST 复用 Remove Background 的视频输入校验、范围裁剪、解码及 PNG 预处理，保留原画面和透明度，全部成功后一次切换当前 Empty 到外部序列。

#### Scenario: Extract a trimmed clip
- **WHEN** 已保存工程中 65 帧视频的 Start 为 20、Offset 为 10、Frames 为 5
- **THEN** 在工程 //AnyImage/ 的独立目录写入素材第 11 至 15 帧 PNG，当前 Empty 以相对路径引用 SEQUENCE，保持 Start 20、Offset 10、Frames 5，开启循环与自动刷新
- **AND** 其他共享用户和原文件保持不变，移走原视频后重开工程仍能播放该序列

#### Scenario: Unsaved project
- **WHEN** 未保存工程时执行提取
- **THEN** 提示先保存工程，保持原引用且不写帧

#### Scenario: Interrupted extraction
- **WHEN** 取消、读写失败或提交前工程路径、目标绑定、播放设置发生变化
- **THEN** 放弃切换，保留用户当前状态，仅清理本次未提交的输出和临时数据
