# 转为世界环境与立体全景

两种转换都读取 Image Empty 当前帧最大的居中 2:1 区域，由 `common/panorama.py` 创建世界环境。

- `features/world.py` 中的 `ConvertToWorld` 和 `anyimage.convert_to_world(source)` 同步创建并设置 World，成功后移除源 Empty。API 返回新 World。
- `features/panorama.py` 中的 `ConvertToPanorama` 和 `anyimage.convert_to_panorama(source)` 共用 `_panorama_job()`，将等距柱状图转换为径向深度表面。API 返回 Job，结果是与 World 共用颜色贴图的全景物体。

```mermaid
flowchart TD
    A["提交原图的居中 2:1 区域"] --> B[generate_panorama_geometry]
    B --> C[采样 12 个透视视图并推理]
    C --> D[融合径向深度与法线]
    D --> E[写出深度、法线与烘焙权重]
    E --> color[检查源对象与图片绑定，载入提交时的颜色贴图]
    color --> F[创建材质与 O Depth Panorama]
    F --> G[烘焙地形并合入天空法线]
    G --> H[World 复用物体的颜色贴图]
```

任务使用偏好设置选择的几何模型。`server/geometry/panorama.py` 负责视图采样、推理、融合与写入，深度和法线共用**处理分辨率上限**。`server/geometry/panorama_relief.py` 以深度为方向基准恢复地形细节，并为天空生成朝内的球面法线。

对象以源 Empty 的位置为全景中心，继承缩放。地形烘焙在 `Subdivide = 6`、`Depth Mask` 开启、`Horizon Bend = 0` 时采样网格法线，按烘焙权重与模型法线过渡。烘焙使用求值网格的 `UVMap`，天空直接取 Server 生成的球面法线。烘焙权重保存在法线贴图的 Alpha 中，合成后将 Alpha 设为 1 并打包贴图。材质独立控制颜色 Bump。成品网格的 `Horizon Bend` 设为 `-0.1`，World 通过 `O Background` 显示由物体旋转驱动的全景环境。导入失败时释放本次创建的数据并恢复原 World，成功后记录 Undo。
