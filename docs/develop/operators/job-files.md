# 序列清理与 Job 文件清理

## 工程序列

完整版和 Lite 的**危险操作**面板都提供 `CleanUnusedSequences`。界面与 Python API 共用 `features/sequences.py` 的两个同步函数。

1. `unused_sequences()` 扫描已保存工程旁 `AnyImage/` 的直接子目录，用 `bpy.utils.blend_paths(absolute=True)` 排除当前工程引用的目录。候选目录必须包含 `frame.0001.png` 或 `frame.0001.exr` 这类编号帧，允许附带 `.anyimage`。正在写入、含链接或混有其他文件的目录会跳过。
2. 确认框显示候选目录数量和总大小。`clean_unused_sequences(preview)` 在删除前重新扫描。清单有变化时需要重新确认，清单一致时删除文件及目录并返回目录数。

**删除不可撤销。** 清理只看当前工程的引用，撤销历史、其他工程或备份仍可能需要这些文件。

## Server 任务文件

完整版的 `DangerZonePanel` 还提供 BlendJob 的 `anyimage.clear_job_files`。Runtime 预览可清理的 Job 目录，确认对话框显示任务数量和总大小。

确认时 Runtime 提交预览中的 Job 清单和服务实例标识，服务端核对后删除任务产物与日志，返回删除数量、大小和保留结果。
