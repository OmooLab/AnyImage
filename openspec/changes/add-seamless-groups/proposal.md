## Why

用户想把选中的物体放进同一个融合组，同时保留原有的场景组织方式。直接用合成器里的 O Seamless 实例表示组，可以让右键菜单和侧栏始终显示同一份结果。

## What Changes

- 物体右键菜单新增 Any Image → 融合组。首项为「新建融合组…」，确认名称即加入所选物体。下方列出已有组，底部「无」将所选物体从全部组移除。
- 每组使用一个 O Seamless 实例和独立的物体 Cryptomatte 名单。首次创建时自动准备 EEVEE 实时合成所需的通道和接线。
- 3D 视图 Any Image 侧栏新增「融合组」面板，每行仅显示一个组名。合成器中的实例增删和改名直接反映到列表。

## Capabilities

### New Capabilities

- `seamless-groups`：按选择管理物体成员、创建合成节点并实时列出融合组。

### Modified Capabilities

无。

## Impact

涉及节点资产、物体菜单、侧栏、翻译、完整版与 Lite 入口及对应测试。沿用现有 O Seamless 原型的效果和参数。
