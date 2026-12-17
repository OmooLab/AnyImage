# New Seamless Group · 新建融合组

多个独立物体在渲染里需要柔和衔接时，用 `anyimage.create_seamless_group([body, arm], name="Body")`。传当前视图层的可渲染物体，省略名称时取首个物体名。

任务返回合成器里的融合组节点。融合发生在合成阶段，物体仍可独立运动。检查最终渲染的接缝和外轮廓，保留节点供[调整成员](set-seamless-group.md)使用。
