## MODIFIED Requirements

### Requirement: A sole image Empty retains its Image identity
静态图没有其他保留的 Empty Image 共用源图时，系统 SHALL 将编辑结果提交到源 Image，保留数据块身份、完整名称与 Fake User 设置，且成功后 SHALL 释放本次临时结果数据。用户手动建立的其他引用 SHALL 保持原绑定。

#### Scenario: A sole Empty is edited
- **WHEN** 唯一使用静态源图的 Empty 完成图片编辑
- **THEN** 其 Image 身份和完整名称保持不变，内容及尺寸更新为结果，保存重开后内容正确，且不保留额外结果 Image

#### Scenario: A user manually references the source in a material
- **WHEN** 唯一 Empty 的静态源图另被用户手动用于材质
- **THEN** 编辑按单独使用提交，材质引用仍绑定同一 Image

#### Scenario: An animated job result is committed
- **WHEN** 当前 Empty收到动图处理结果，无论源 Image 是否独占
- **THEN** 系统 SHALL 在独占时原位更新 Image，保留身份、名称与 Fake User。共享时仅为当前目标创建独立序列 Image，按源完整名称请求命名，保留其他用户和源媒体。沿用 Start 并开启 Cyclic，Offset 等于首文件编号减一，Frames 等于产出数量并开启自动刷新
