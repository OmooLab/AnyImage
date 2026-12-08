## MODIFIED Requirements

### Requirement: Results replace the image at the target node

系统 SHALL 在成功后保留目标节点、位置、连线和纹理设置，并在该节点使用结果图片。静态源图独占时 SHALL 保留 Image 身份、名称与 Fake User；源图有其他实际使用者时 SHALL 仅替换当前节点图片绑定并保持其他使用者和原图不变。结果 SHALL 继承源色彩空间、正确保存透明信息并支持保存重开。

#### Scenario: A sole image is processed
- **WHEN** 目标节点独占静态源图并完成去背景或放大
- **THEN** 原 Image 内容及尺寸更新为结果，身份和名称保留，临时结果被释放

#### Scenario: Other users share the image
- **WHEN** 另一纹理节点或 Empty 等数据使用者仍引用源图
- **THEN** 当前节点使用独立处理结果，其他使用者继续使用未改变的原图

#### Scenario: Only a fake user is present
- **WHEN** 静态源图除当前节点外只有 Fake User 或编辑器显示引用
- **THEN** 系统保留源 Image 身份并更新内容

#### Scenario: Background removal succeeds
- **WHEN** 用户对节点执行 Remove Background 成功
- **THEN** 图片带有处理后的透明信息，材质原有连线和渲染设置保留

#### Scenario: An animated job result is committed
- **WHEN** 目标 Color 或 Image Texture 节点收到动图处理结果，无论源 Image 是否独占
- **THEN** 系统 SHALL 在独占时原位更新 Image，保留身份、名称与 Fake User。共享时仅为当前目标创建独立序列 Image，按源完整名称请求命名，保留其他用户和源媒体。沿用 Start 并开启 Cyclic，Offset 等于首文件编号减一，Frames 等于产出数量并开启自动刷新
