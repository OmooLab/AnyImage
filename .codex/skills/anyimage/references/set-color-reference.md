# Set Color Reference · 设置色彩参考

从素材里选一张最接近目标氛围、主体色彩有代表性的图。用 `anyimage.set_color_reference(target)` 把它设为当前场景的参考，任务返回原目标。

静图直接引用原图片。视频和序列取当前帧的静态副本，先停在光照有代表性的帧。任务成功后，对其他图片执行[匹配参考图色彩](match-color-reference.md)。
