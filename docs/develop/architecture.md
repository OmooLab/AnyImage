# 程序架构

## 从入口到功能

源码位于 `src/anyimage/`。界面通过 Operator 读取交互上下文，脚本通过 [Python API](api.md) 传入目标。两者在 `features/` 复用图像处理、几何创建和结果写回逻辑。

| 模块 | 职责 |
| --- | --- |
| `__init__.py`、`__init__.lite.py` | 注册和注销各版插件，导出公开函数 |
| `api.py`、`api.lite.py` | 汇总各版本的公开函数，用 `__all__` 指定导出名称 |
| `features/` | 按功能组织 Operator 和执行代码，复杂功能包以 `operators.py` 为入口 |
| `common/` | [多个功能共用的 Blender 侧代码](common.md) |
| `runtime.py`、`runtime.lite.py` | 配置本版的 BlendJob Runtime，提供 `JobOperator` |
| `server/` | 在独立进程内管理模型、推理和写出[任务产物](outputs.md) |

普通编辑直接执行并返回结果。逐帧处理或 Server 推理使用生成器。Operator 在 `run(context)` 中执行生成器，API 通过 `runtime.submit(steps)` 提交生成器并返回 Job。生成器在 Blender 主线程运行，使用 `yield from runtime.call(...)` 把可序列化的参数交给 Server。收到结果后，主线程检查目标，再写回 Blender 数据。详见 [BlendJob 与 Server](runtime.md)。

## 注册与版本

完整版与 Lite 各自维护 `CLASSES`、`TOOLS` 和 `MENUS`。类型按设置、Operator、Menu、Panel 的顺序注册，注销时反序遍历。两个入口分别组合翻译分组，挂接快捷键、参考图缓存和融合组更新回调。Runtime 最后注册，最先注销。

`tools/editions.py` 将 Lite 的 `__init__.lite.py`、`api.lite.py`、`runtime.lite.py` 分别打包为 `__init__.py`、`api.py`、`runtime.py`。

## 设置与界面

- `preferences.py` 定义公共偏好，`ai_preferences.py` 增加模型、设备和推理设置。通过 `addon_preferences()` 读取。
- `properties.py` 定义基础场景设置 `SettingsLite` 和工具属性，`ai_ui.py` 定义完整版 `Settings`。两版均使用 `Scene.anyimage_settings`。
- `menus.py`、`panels.py` 和 `tools.py` 提供公共及 Lite 界面，`ai_ui.py` 提供完整版菜单、面板和立体裁切工具。`keymaps.py` 管理快捷键。

Any Image 创建的图片网格带有 `o_image_object` 标记。烘焙完成后移除标记，保留普通网格和材质。Undo 可恢复原修改器和标记。
