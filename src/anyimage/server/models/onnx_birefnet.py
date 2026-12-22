"""BiRefNet Lite foreground probabilities with ImageNet normalization."""

from pathlib import Path

from ..media import restore_alpha_mask
from .onnx_runtime import create_session as create_runtime_session
from .onnx_runtime import run_session


def create_session(model_directory, requested_device="auto"):
    return create_runtime_session(Path(model_directory) / "model.onnx", requested_device)


def infer_alpha(session, image):
    import numpy as np
    from PIL import Image

    resized = image.resize((1024, 1024), Image.Resampling.BILINEAR)
    rgb = np.asarray(resized, dtype=np.float32) / 255.0
    rgb -= np.array((0.485, 0.456, 0.406), dtype=np.float32)
    rgb /= np.array((0.229, 0.224, 0.225), dtype=np.float32)
    tensor = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None])
    alpha, = run_session(session, ["alpha"], {"image": tensor})
    if alpha.shape != (1, 1, 1024, 1024):
        raise RuntimeError("BiRefNet Lite returned an unexpected mask shape")
    return restore_alpha_mask(alpha[0, 0], image.size)
