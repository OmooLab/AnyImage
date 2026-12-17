# 安装

## 选择版本

**Any Image Lite** 安装后即可使用提取帧、重设画框、转为面片等本地工具。**Any Image** 完整版也能直接使用这些工具，并提供移除背景、2倍高清等 AI 功能。首次设置 AI 服务器时会一并准备独立环境和三个默认模型。

## 安装条件

- Blender 版本 4.5+
- 非 Microsoft Store、Steam 版 Blender (可能出现依赖安装或加载异常)

## 安装方式

### 拖入 Blender

按住下方按钮，将它拖到 Blender 窗口中。

第一次拖入时，Blender 会询问是否添加 Any Image 扩展仓库。确认后，再拖入一次即可安装。

--8<-- "docs/includes/install.html"

### 手动安装

点击安装按钮下方的 **download**，下载适合当前系统的 Zip 文件，请勿解压。

打开 Blender，进入 **Edit > Preferences > Add-ons**，点击右上角菜单中的 **Install from Disk**，选择刚下载的 Zip 文件。

## 从剪贴板开始

在 3D 视图或节点编辑器中按 **Ctrl+Shift+V**，macOS 使用 **Cmd+Shift+V**。想新建参考图或图像节点，先取消选择。只选中一张可编辑的静态参考图或一个带静态贴图的图像节点时，粘贴会替换它的图片。
