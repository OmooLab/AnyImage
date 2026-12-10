# 转为面片、转为凹凸面与转为浮雕

普通面片入口位于 `operators/convert_to_plane.py`。`operators/depth_plane.py` 将整张图提交给 MoGe，在结果返回后用提交时留下的颜色贴图创建材质，并用深度与法线创建对象。三种面片共用 `common/conversion.py` 的网格创建、修改器配置和源对象替换流程。

```mermaid
flowchart TD
    source["整张原图"] --> type{"转换类型"}
    type -->|面片| material["用原始颜色创建材质"]
    type -->|凹凸面或浮雕| ai["MoGe 生成深度与法线"]
    ai --> checked["检查源对象与图片绑定"]
    checked --> material
    material --> result["创建面片和对应的节点修改器"]
```

普通面片支持静态图、视频和编号序列。静态图和动图都生成 Linear Rec.709 的 `_color` 贴图。动图由 Blender 逐帧写为 EXR 序列，完整版和 Lite 共用此流程。Color 纹理保留 Start，按实际首帧和帧数设置 Offset 与 Frames，开启循环和自动刷新。凹凸面和浮雕使用静态图或动画的当前帧。基础网格以局部中心为原点，对象矩阵补偿源 Empty 的显示范围。

Depth 与 Relief 从 Preferences 读取几何模型、分辨率级别和 AI 输入上限。`create_depth_plane_object()` 导入产物并创建修改器。Blender 在提交时留存颜色贴图。回填时，原场景中的源 Object 仍绑定同一 Image 就可替换，材质与几何都使用提交时的图像尺寸和内容。`O Depth Plane` 使用相机 XYZ 与对象空间法线构建深度表面；`O Depth Relief` 使用深度 Z 与切线空间法线构建浮雕。

节点构建见[节点资产](../node-assets.md)，文件协议见[Job 产物](../outputs.md)。
