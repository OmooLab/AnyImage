"""Translations for AI-only workflows; the full edition combines both catalogs."""


# 服务器与运行环境
ENVIRONMENT = {
    'Server': '服务器',
    'Set up the AI environment': '设置运行环境',
    'Open the Any Image add-on preferences': '打开「任意图！」插件偏好设置',
    'Server Root Folder': '服务器根目录',
    'Choose where Any Image stores its AI environment, downloaded models, and job files.': '选择「任意图！」存放 AI 环境、已下载模型和任务文件的位置。',
    'Choose a Server Location': '请选择服务器位置',
    'Choose a location with a regular .anyimage directory': '请选择包含普通 .anyimage 目录的位置',
    'Choose an installation folder or an existing .anyimage folder': '选择安装位置或已有的 .anyimage 文件夹',
    'Download Python, packages, and AI models from mirrors in China': '从国内镜像下载 Python、依赖包和 AI 模型',
    'Continue': '继续',
    'Enable "Allow Online Access" in Edit > Preferences > System.': '请在「编辑 > 偏好设置 > 系统」中开启「允许联网」。',
    'Use existing environment. No download needed.': '使用已有运行环境，无需下载',
    'Use existing environment (about {size:.0f} MB to download, {minutes} min)': '使用已有运行环境，需下载约 {size:.0f} MB，预计 {minutes} 分钟',
    'Set up environment (about {size:.0f} MB to download, {minutes} min)': '设置运行环境，需下载约 {size:.0f} MB，预计 {minutes} 分钟',
    'Install the Any Image Environment first': '请先安装「任意图！」运行环境',
}


# 模型管理
MODELS = {
    'Models Loaded': '已加载 AI 模型',
    'Download the selected model in Preferences > Add-ons > Any Image > AI.': '请在偏好设置 > 插件 > Any Image > AI 中下载对应模型。',
    'Download Model': '下载模型',
    'Download Again': '重新下载',
    'Download': '下载',
    'Validation failed': '校验失败',
    'Unload': '卸载',
    'Unload Models': '卸载模型',
    'Free memory used by loaded models': '释放已加载模型占用的内存',
    'Downloading {item}': '{item} 下载中',
    'Downloading {item} {rate}': '{item} 下载中 {rate}',
    'Downloading {item} (mirror)': '{item} 下载中（镜像）',
    'Downloading {item} (mirror) {rate}': '{item} 下载中（镜像） {rate}',
    'Loading {model}': '{model} 加载中',
    '{model} ready': '{model} 已就绪',
    '{description}; license: {license}': '{description}；许可证：{license}',
}


# 处理设置
PROCESSING = {
    'AI Processing Device': 'AI 运算设备',
    'Choose the CPU or GPU used to run AI models.': '选择运行 AI 模型的 CPU 或 GPU。',
    'Maximum AI Input Size': '处理分辨率上限',
    'Limit the longest input edge for depth and normal generation and upscaling': '仅限制深度生成、法线生成和2倍高清的输入长边',
    'Image long edge must be smaller than Maximum AI Input Size ({size} px)': '图像最长边必须小于处理分辨率上限（{size} 像素）',
    '{job}  [ {tier} ]': '{job}  [ {tier} ]',
    'Frame {index}/{count}': '第 {index}/{count} 帧',
}


# 深度与法线
AI_GEOMETRY = {
    'Model': '模型',
    'Select the default model to follow Preferences': '选择默认模型以跟随偏好设置',
    'Depth & Normal Model': '深度与法线模型',
    'Choose the AI model used to generate depth and surface normals.': '选择用于生成深度和表面法线的 AI 模型。',
    'Generate depth and surface normals with the fastest MoGe-2 option.': '使用速度最快的 MoGe-2 模型生成深度和表面法线。',
    'Generate depth and surface normals with a balance of processing speed and detail.': '兼顾处理速度和细节，生成深度和表面法线。',
    'Generate depth and surface normals with MoGe-3, refining the prediction in three steps.': '使用 MoGe-3 生成深度和表面法线，通过三个步骤细化预测结果。',
    'MoGe 3 Refine Steps': 'MoGe 3 细化次数',
    'Number of geometry refinement steps after the initial prediction': '初始预测后的几何细化次数',
    'MoGe Resolution Level': 'MoGe 分辨率级别',
    'Higher levels capture finer detail but use more time and memory': '级别越高，细节越丰富，耗时和内存占用也越多',
    'Normal Map': '法线贴图',
    'Generate normals for Flat and Solid. Depth shapes always include normals': '为面片和体块生成法线贴图。凹凸体块和对称凹凸始终生成法线贴图',
    'Convert to Depth Plane': '转为凹凸面',
    "Use AI-estimated depth to turn the image into a 3D surface that follows the source image's perspective.": '使用 AI 估计的深度，将图像转换为符合原图透视的三维表面。',
    'Convert to Relief': '转为浮雕',
    'Use AI-estimated depth to create a raised relief on a flat base.': '使用 AI 估计的深度，在平坦底面上创建凸起的浮雕。',
    'Depth Symmetry': '对称凹凸',
    'Depth Solid': '凹凸体块',
    'Preparing depth conversion': '深度转换准备中',
    'Generating depth texture': '深度纹理生成中',
    'Generating surface normal': '表面法线生成中',
    'Depth conversion data is ready': '深度转换数据已就绪',
    'Depth Plane is ready': '凹凸面已就绪',
    'Relief is ready': '浮雕已就绪',
    'Flat is ready': '面片已就绪',
    'Solid is ready': '体块已就绪',
    'Depth Symmetry is ready': '对称凹凸已就绪',
    'Depth Solid is ready': '凹凸体块已就绪',
}


# 全景
PANORAMA = {
    'Convert to Panorama': '转为立体全景',
    'Turn a still panoramic image into a surrounding 3D surface using AI-estimated depth.': '使用 AI 估计的深度，将静态全景图像转换为环绕的三维表面。',
    'Not enough memory to prepare the image': '内存不足，无法准备图像',
    'Preparing panorama conversion': '全景转换准备中',
    'Generating panorama view {index}/{total}': '全景视角生成中 {index}/{total}',
    'Merging panorama depth maps': '全景深度图合并中',
    'Panorama conversion data is ready': '全景转换数据已就绪',
    'Panorama is ready': '全景已就绪',
}


# 图像放大
UPSCALE = {
    'Upscale Image Model': '2倍高清模型',
    'Model used to upscale images': '用于生成2倍高清图像的模型',
    'Enlarge images to twice their width and height with fast, restrained detail enhancement.': '将图像的宽高放大至两倍，快速、适度地增强细节。',
    'Enlarge images to twice their width and height with stronger detail enhancement.': '将图像的宽高放大至两倍，更明显地增强细节。',
    'Enlarge images to twice their width and height with detailed texture enhancement. Requires more processing time.': '将图像的宽高放大至两倍，增强纹理细节。需要更长的处理时间。',
    'Upscale Image': '2倍高清',
    'Upscale': '2倍高清',
    'Upscale the image by 2x with an AI model': '使用 AI 模型生成2倍高清图像',
    'HDR image contains invalid color or alpha values': 'HDR 图像包含无效的颜色或透明度值',
    'Invalid linear upscale result': '线性图像放大结果无效',
    'The source image color space changed during upscale': '放大期间源图像的颜色空间发生了变化',
    'HDR upscale requires Linear Rec.709': 'HDR 图像需使用 Linear Rec.709 颜色空间才能进行 2 倍高清',
    'Upscale ({width} × {height})': '2倍高清（{width} × {height}）',
    'Starting image upscale': '2倍高清启动中',
    'Preparing upscale input': '2倍高清输入图像准备中',
    'Upscaling image': '2倍高清图像生成中',
    'Image upscale complete': '2倍高清已完成',
}


# 背景移除
BACKGROUND_REMOVAL = {
    'Remove Background Model': '背景移除模型',
    'Model used to remove image backgrounds': '用于移除图像背景的模型',
    'Remove backgrounds at 1024 px processing resolution while preserving soft, semi-transparent edges.': '以 1024 像素处理分辨率移除背景，保留柔和的半透明边缘。',
    'Remove backgrounds at 1024 px by selecting the highest-scoring of three foreground masks.': '以 1024 像素处理分辨率移除背景，从三个前景遮罩中选择评分最高的一个。',
    'Remove Background': '移除背景',
    'Remove the image background with the selected AI model': '使用所选 AI 模型移除图像背景',
    'Preparing frames': '正在准备序列帧',
    'Starting image background removal': '背景移除启动中',
    'Removing background': '背景移除中',
    'Writing transparent PNG': '透明 PNG 写入中',
    'Image background is removed': '图像背景已移除',
}


# 立体裁切
AI_CUTOUT = {
    'Experimental Features': '实验性功能',
    'Local': '本地',
    'Delight': '去光照',
    'Remove lighting from the reference image and skip color compensation on import': '去除参考图中的光照，导入时跳过颜色校准',
    'Smart Low Poly': '智能低模',
    'Generate a low-poly triangle mesh for 10 additional Tripo credits': '生成低面数三角网格，额外消耗 10 个 Tripo 积分',
    'Turn off to keep available normal maps and derive roughness with O Texture to Layer': '关闭后保留模型自带的法线贴图，通过 O Texture to Layer 推导粗糙度',
    "Don't Ask Again": '下次不提醒',
    'Skip confirmation before uploading the selection and spending Tripo credits': '上传选区并消耗 Tripo 积分前跳过确认',
    'Tripo API Key': 'Tripo API 密钥',
    'Tripo authentication failed. Check the API key in Any Image preferences under Cutout': 'Tripo 认证失败，请检查 Any Image 偏好设置中立体裁切的 API 密钥',
    'Insufficient Tripo credits. Top up your Tripo account': 'Tripo 积分不足，请为 Tripo 账户充值',
    'Tripo concurrency limit reached. Wait for a task to finish': 'Tripo 同时生成的任务已达上限，请等待已有任务完成',
    'Too many Tripo requests. Try again later': 'Tripo 请求过于频繁，请稍后再试',
    'Generate textured models from Cutout selections using the paid Tripo API': '通过付费的 Tripo API 将立体裁切选区生成带贴图的模型',
    'Enable Tripo in Experimental Features': '请在实验性功能中开启 Tripo',
    'Enable the Blender glTF 2.0 importer before using Tripo': '请先启用 Blender 的 glTF 2.0 导入插件',
    'Set the Tripo API Key in Any Image preferences under Cutout': '请在 Any Image 偏好设置的立体裁切中填写 Tripo API 密钥',
    'Upload the selection to Tripo and spend about {credits} credits?': '将选区上传至 Tripo，预计消耗 {credits} 积分，是否继续？',
    'Generate Model': '生成模型',
    'Uploading selection to Tripo': '正在上传选区至 Tripo',
    'Generating Tripo model': '正在生成 Tripo 模型',
    'Downloading Tripo model': '正在下载 Tripo 模型',
    'Importing Tripo model': '正在导入 Tripo 模型',
    'Tripo model is ready': 'Tripo 模型已生成',
    'Build the image selection as a Cutout shape': '将图像选区构建为立体裁切形状',
    'Preparing Cutout Selection': '立体裁切选区准备中',
    'Generating Cutout artifacts': '立体裁切数据生成中',
    'Cutout artifacts are ready': '立体裁切数据已就绪',
    'The normal texture is missing; the shape was created without it': '缺少法线贴图，已继续生成物体',
}
