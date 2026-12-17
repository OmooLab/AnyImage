# 开发文档总览

Any Image 的界面和 Python API 共用 `src/anyimage/features/` 中的功能实现。Blender 主线程负责读写场景，完整版可通过 BlendJob 调用独立的 AI Server。

| 主题 | 查阅内容 |
| --- | --- |
| [程序架构](architecture.md) | 模块职责、完整版与 Lite 的注册和配置 |
| [Python API](api.md) | 公开函数、返回值与任务回调 |
| [Operator 索引](operators/index.md) | 按功能查找交互逻辑与源码 |
| [Blender 公共能力](common.md) | 图像编辑、手势、材质与几何 |
| [BlendJob 与 Server](runtime.md) | 生成器、任务调度、推理与模型管理 |
| [Job 产物](outputs.md) | 图像、序列、深度与法线的文件协议 |
| [节点资产](node-assets.md) | 节点组源码、构建和验证 |
| [开发与发布](development.md) | 环境、测试、打包和文档发布 |
