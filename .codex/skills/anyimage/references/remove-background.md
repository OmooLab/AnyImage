# Remove Background · 移除背景

主体清楚、背景杂乱时，用 `anyimage.remove_background(target)` 自动去底。结果写回原目标并返回它。已有透明度会与识别出的蒙版相乘，透明轮廓已经干净时可以跳过。

换深浅两种底色检查发丝、孔洞和残边。小范围误删或残留用[局部显隐](mask.md)修补。继续做 [Cutout](cutout.md) 时，单个主体可以直接用全图，多个主体只需粗圈分开。
