## ADDED Requirements

### Requirement: 从物体右键管理融合组

完整版和 Lite 版 SHALL 在物体模式的 Any Image 子菜单中提供「融合组」，按当前所选物体操作，成员独立于 Collection。

#### Scenario: 新建并加入

- **WHEN** 用户选中 A、B 打开融合组菜单
- **THEN** 首项为「新建融合组…」，下方列出现有组
- **AND** 确认名称后创建一个包含 A、B 的组，取消时场景保持原状

#### Scenario: 部分成员已加入

- **WHEN** 岩石组已有 A，用户选中 A、B 并点击岩石组名
- **THEN** 岩石组包含 A、B 各一次，其他组保留原成员
- **AND** 再次打开时岩石组显示勾选，加入操作禁用

#### Scenario: 清除全部成员关系

- **WHEN** A 同属岩石和路面，用户选中 A、B 后执行「无」
- **THEN** 从所有融合组移除 A、B，保留空组和已有参数
- **AND** 撤销一次恢复原名单

### Requirement: 融合组对应独立的合成器实例

系统 SHALL 以每个顶层 O Seamless 实例表示一个组，使用物体 Cryptomatte 指定成员。

#### Scenario: 首次创建与连续添加

- **WHEN** 用户在同一视图层依次创建两组
- **THEN** 两个实例依次处理 Image，共用 Depth，各自的 CryptoObject 提供 Pick 给 ID 和 Matte 给 Matte
- **AND** 原图像下游继续接收链尾结果，EEVEE 视口可见效果

#### Scenario: 手动复制或改线

- **WHEN** 用户修改共用同一 Cryptomatte 的复制实例的成员
- **THEN** 仅目标实例取得更新后的独立名单
- **AND** 若目标 Matte 已改为自定义接线，操作提示原因并保留接线

### Requirement: 面板实时列出融合组

3D 视图 Any Image 侧栏 SHALL 提供只读融合组面板，每个当前场景顶层 O Seamless 实例一行，仅显示名称。

#### Scenario: 直接编辑节点

- **WHEN** 用户在合成器添加、复制、修改标签、删除或撤销删除 O Seamless 实例
- **THEN** 侧栏自动刷新，菜单再次打开时与面板名称和顺序一致
- **AND** 空标签回退到实例名，重复标签可区分

#### Scenario: 切换场景与重开文件

- **WHEN** 用户切换场景或保存后重开文件
- **THEN** 面板反映当前节点树，空场景显示「暂无融合组」，浏览面板不会创建节点
