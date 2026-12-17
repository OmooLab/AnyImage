# 转为面片、转为凹凸面与转为浮雕

普通面片入口位于 `features/plane.py`。凹凸面与浮雕共用 `features/depth_plane.py` 的 `_depth_plane_job()`。三种面片都由 `common/conversion.py` 创建网格、配置修改器并替换源 Image Empty。三个 Python 接口均返回 Job，新网格继承源物体的全部集合。若源物体由多个场景共享，先在当前场景创建独立副本。

```mermaid
flowchart TD
    source["整张原图"] --> type{"转换类型"}
    type -->|面片| material["用原始颜色创建材质"]
    type -->|凹凸面或浮雕| ai["MoGe 生成深度与法线"]
    ai --> checked["检查源对象与图片绑定"]
    checked --> material
    material --> result["创建面片和对应的节点修改器"]
```

普通面片支持静态图和编号序列，视频需先提取帧。完整版和 Lite 都在本地生成 Linear Rec.709 的 `_color` 贴图。静图直接完成，序列逐帧写入 EXR。序列纹理保留 Start，按实际首帧和帧数设置 Offset 与 Frames，开启循环和自动刷新。基础网格以局部中心为原点，对象矩阵补偿源 Empty 的显示范围。

凹凸面和浮雕读取静态图或动画的当前帧，从偏好设置读取几何模型、分辨率级别和 AI 输入上限。Blender 留存当前帧的颜色贴图，通过 `yield from runtime.call("generate_depth_plane_geometry", parameters)` 请求深度和法线。结果返回后，先检查原场景的源对象仍绑定同一 Image，再用 `create_depth_plane_object()` 创建对象和修改器。

`O Depth Plane` 使用相机 XYZ 与对象空间法线构建深度表面。`O Depth Relief` 使用深度 Z 与切线空间法线构建浮雕。

节点构建见[节点资产](../node-assets.md)，文件协议见[Job 产物](../outputs.md)。
