# Unused Sequences · 查看未使用的序列

想知道项目能腾出多少空间时，先用 `preview = anyimage.unused_sequences()`。它同步返回候选目录及各帧字节数，只列出当前工程未引用的旧序列，自动跳过本次会话中受保护的目录。

`len(preview)` 是目录数，`sum(sum(files.values()) for files in preview.values())` 是总字节数。列出目录供用户核对，保留这份结果供[清理序列](clean-unused-sequences.md)使用。
