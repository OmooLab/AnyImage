# 功能索引

界面通过 Operator 取得当前上下文，脚本通过 [Python API](../api.md) 传入目标。两者共用 `src/anyimage/features/` 下的实现。下表中的路径相对于这个目录。

## 图片编辑

| 功能 | 源码 | 技术要点 |
| --- | --- | --- |
| [粘贴剪贴板图像](paste-clipboard-image.md) | `clipboard/` | 粘贴目标、重复图片识别、共享画笔纹理 |
| [重设画框](frame.md) | `frame/` | 多图投影、相交处的深度排序、透明边缘采样 |
| [局部显隐](mask.md) | `mask.py` | Alpha 运算、整笔覆盖率 |
| [透视校正](rectify.md) | `rectify.py` | 四角排序、逆向采样、裁边后的位置 |
| [色彩匹配](color-match.md) | `color_match/` | 色板面积分配、明度映射、序列一致性 |
| [移除背景](remove-bg.md) | `remove_bg.py` | 目标绑定、共享材质、遮罩合成 |
| [2倍高清](upscale.md) | `upscale.py` | 分块拼接、HDR 暗部偏色 |

## 建模、环境与合成

| 功能 | 源码 | 技术要点 |
| --- | --- | --- |
| [立体裁切](cutout.md) | `cutout/` | 轮廓三角剖分、深度图扩边、镜像法线 |
| [转为面片](to-plane.md) | `to_plane.py` | 图片偏移、网格细分、序列材质 |
| [转为凹凸面](to-depth-plane.md) | `to_depth_plane.py` | 从相机坐标重建表面、切开前后景 |
| [转为浮雕](to-relief-plane.md) | `to_depth_plane.py` | 参考平面拟合、平底浮雕的高度计算 |
| [转为世界环境](to-world.md) | `to_world.py` | 全景裁剪、背景与照明 |
| [转为立体全景](to-panorama.md) | `to_panorama.py` | 多视图深度融合、地形与天空的法线 |
| [烘焙网格](bake-mesh.md) | `bake_mesh/` | 修改器求值、UV 图集、切线空间法线 |
| [融合组](seamless.md) | `seamless.py` | 合成器接线、接缝检测、组成员存储 |

## 序列与维护

| 功能 | 源码 | 技术要点 |
| --- | --- | --- |
| [提取帧](extract-frames.md) | `sequences.py` | 播放范围、逐帧解码、写回时机 |
| [清理未使用的序列](clean-unused-sequences.md) | `sequences.py` | 目录识别、工程引用、删除前复核 |
| [AI 环境管理](ai-setup.md) | `ai_setup.py` | 安装状态、模型校验、会话缓存 |

BlendJob 负责清理 Server 的任务目录和日志，详见 [Job 产物](../outputs.md)中的「Job 文件清理」。
