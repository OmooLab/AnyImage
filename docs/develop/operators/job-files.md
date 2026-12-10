# 序列清理与 Job 文件清理

## 工程序列

完整版和 Lite 的**危险操作**面板都提供 `CleanUnusedSequences`。`operators/clean_sequences.py` 扫描工程旁的 `AnyImage/`，核对工程归属、帧文件和清单，排除当前会话生成或仍被引用的目录。确认对话框显示数量和大小。删除会直接移除磁盘文件，其他工程和备份可能仍在引用它们。

## Server 任务文件

BlendJob 注册 `anyimage.clear_job_files` 和确认 Operator，`DangerZonePanel` 提供入口。Runtime 在服务空闲时预览可清理的 Job 目录，确认对话框显示任务数量和总大小。

确认时 Runtime 提交预览中的 Job 清单和服务实例标识，服务端核对后删除任务产物与日志，返回删除数量、大小和保留结果。
