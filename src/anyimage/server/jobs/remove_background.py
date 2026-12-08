from ..media.frames import job_frames, npy_output, write_frame
from ..model_catalog import BACKGROUND_MODELS
from ..models import model_adapter


def infer_mask(model, adapter, rgba):
    import numpy as np
    from PIL import Image

    if rgba.dtype != np.uint8:
        raise ValueError("Background removal requires byte RGBA input")
    rgb = rgba[..., :3].copy()
    rgb[rgba[..., 3] == 0] = 0
    alpha = adapter.infer_alpha(model, Image.fromarray(rgb))
    if alpha.shape != rgba.shape[:2] or not np.isfinite(alpha).all() or alpha.min() < 0 or alpha.max() > 1:
        raise ValueError("Invalid background alpha result")
    return alpha


def run(context, parameters):
    """Write one mask per input frame at source resolution."""
    import numpy as np

    if parameters["model"] not in BACKGROUND_MODELS:
        raise ValueError(f"Unknown background removal model: {parameters['model']}")
    context.progress(0.02, "Starting Environment")
    context.check_cancelled()
    context.directory.mkdir(parents=True, exist_ok=True)
    count = len(parameters["inputs"])
    context.progress(0.12, "Loading {model}", model=parameters["model"])
    model, _ = context.resource("model_manager").get_session(parameters["model"], parameters["device"])
    adapter = model_adapter(parameters["model"])
    context.check_cancelled()
    context.progress(0.35, "Removing background")
    with npy_output(context, "alpha") as output:
        for frame in job_frames(context, parameters, progress_start=0.35):
            alpha = infer_mask(model, adapter, frame)
            context.check_cancelled()
            write_frame(output, np.asarray(alpha, dtype=np.float32), count)
    context.progress(1.0, "Image background is removed")
    return {"alpha": "alpha.npy"}
