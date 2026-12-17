# Clean Unused Sequences · 清理序列

先[查看未使用的序列](unused-sequences.md)，核对其他工程和备份是否仍在使用。**删除无法撤销**，用户明确确认这批目录后再执行。

`anyimage.clean_unused_sequences(preview)` 接收已核对的完整快照，任务返回删除的目录数。若清单发生变化，重新列出差异并确认范围。
