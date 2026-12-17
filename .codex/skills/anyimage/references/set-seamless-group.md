# Set Seamless Group · 调整融合组成员

用 `anyimage.set_seamless_group([obj], group)` 将物体加入当前场景的融合组。传入[新建融合组](create-seamless-group.md)返回的节点。已有的其他组成员关系会保留。

`anyimage.set_seamless_group([obj], None)` 会让物体退出**所有融合组**。任务返回传入物体组成的元组。
