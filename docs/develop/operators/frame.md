# 重设画框

`FrameImages` 管理矩形拖拽和预览。松开鼠标后，它先确认画框有效且所选对象未变，再调用 `sequence_input_ready()` 检查输入。检查通过后，内部 Operator `CompositeFrame` 接收屏幕边界并在主线程合成，进度和取消由 [BlendJob](../runtime.md) 管理。两个类型都在 `operators/frame_tool/operators.py` 定义。`projection.py` 负责视图投影和定位，`compositing.py` 负责像素深度排序与边界采样。

```mermaid
flowchart TD
    A[拖出屏幕矩形] --> B[冻结视图矩阵并收集选中图片]
    B --> C[检查矩形与 active 图片的有效投射交集]
    C --> D[按 Region 与画框分辨率上限计算输出尺寸]
    D --> E[观察射线投影到各图片平面]
    E --> F[按样本深度从远到近合成，等深度 active 优先]
    F --> G[边界覆盖采样与独立 Alpha]
    G --> H[提交静态图或序列并复用 active Object]
    H --> I[删除其他参与图片对象并提交 Undo]
```

最后选中的活动图片决定输出范围。活动图片为静态图时，其他动画素材只取当前帧。活动图片为动画时，选区内有视频就提示用户先提取帧。逐帧合成使用活动序列的播放区间，其他素材按对应场景帧采样。`sequence_output()` 将结果写入独立的 `_frame` 目录。

正交视图接受有限深度，透视视图采样观察方向前方的交点。交叠检查采用连续投影范围；输出尺寸受 Region、最长边上限和总像素上限约束。

源图像先转换到 linear Rec.709 工作空间，再进行插值和合成；byte 与 HDR 可混合参与，输出按 active 图像的像素解释编码。RGB 与 Alpha 分别累计，保留被**局部显隐**隐藏的有效颜色。边界使用覆盖采样，内部复用直接采样，避免黑边和不必要的模糊。结果平面朝向观察者，位置由 active 图片的有效深度确定。

**重设画框**保留 active 对象身份、名称和 Collection；图像替换复用 [Common](../common.md) 的共享数据与失败恢复逻辑。
