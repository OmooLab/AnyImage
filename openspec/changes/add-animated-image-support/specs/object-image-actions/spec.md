## MODIFIED Requirements

### Requirement: Object actions isolate their result
系统 SHALL 在对象操作成功后只改变发起对象的 Color 显示结果，并保留对象几何、Modifier、其他材质节点和 `o_image_object`。静态 Image 独占时 SHALL 保留其身份并更新内容；Image 或 Material 被其他目标共享时 SHALL 隔离发起对象所需的数据后再提交。

#### Scenario: The Color image and Material are exclusive
- **WHEN** 发起对象独占 Material，且静态 Color Image 没有其他实际用户
- **THEN** 系统保留 Image 身份并以处理结果更新其内容

#### Scenario: The Color image is shared by another node
- **WHEN** 其他节点或 Image Empty 仍引用同一 Color Image
- **THEN** 发起对象的 Color 节点使用独立结果，其他用户继续使用原图

#### Scenario: The Material is shared by another object
- **WHEN** 另一对象使用发起对象的同一 Material
- **THEN** 系统为发起对象隔离当前材质槽并提交结果，另一对象继续使用原 Material 与原 Color

#### Scenario: The user undoes an object action
- **WHEN** 用户撤销一次成功的对象 Remove Background 或 Upscale
- **THEN** 对象材质槽、Color Image 内容或绑定恢复到操作前状态

#### Scenario: An animated job result is committed
- **WHEN** 目标 Color 或 Image Texture 节点收到动图处理结果，无论源 Image 是否独占
- **THEN** 系统 SHALL 在独占时原位更新 Image，保留身份、名称与 Fake User。共享时仅为当前目标创建独立序列 Image，按源完整名称请求命名，保留其他用户和源媒体。沿用 Start 并开启 Cyclic，Offset 等于首文件编号减一，Frames 等于产出数量并开启自动刷新
