"""Select the highest-scoring foreground mask from the official BEN3 graph."""

from pathlib import Path

from ..media import restore_alpha_mask
from .onnx_runtime import create_session as create_runtime_session
from .onnx_runtime import run_session


def create_session(model_directory, requested_device="auto"):
    return create_runtime_session(Path(model_directory) / "ben3.onnx", requested_device)


def infer_alpha(session, image):
    import numpy as np
    from PIL import Image

    resized = image.resize((1024, 1024), Image.Resampling.LANCZOS)
    pixels = np.asarray(resized).transpose(2, 0, 1)
    tensor = np.ascontiguousarray(pixels[None], dtype=np.float32)
    tensor /= 255.0
    masks, scores = run_session(session, ["masks", "scores"], {"images": tensor})
    if masks.shape != (1, 3, 1024, 1024) or scores.shape != (1, 3) or not np.isfinite(scores).all():
        raise RuntimeError("BEN3 returned invalid mask candidates or scores")
    return restore_alpha_mask(masks[0, scores[0].argmax()], image.size)
