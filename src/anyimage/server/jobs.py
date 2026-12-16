"""Run background removal and upscaling on static images and sequences."""

import numpy as np
from PIL import Image

from .media import job_frames, npy_output, write_frame
from .model_catalog import BACKGROUND_MODELS, UPSCALE_MODELS
from .models import model_adapter


def infer_mask(model, adapter, rgba):
    if rgba.dtype != np.uint8:
        raise ValueError("Background removal requires byte RGBA input")
    rgb = rgba[..., :3].copy()
    rgb[rgba[..., 3] == 0] = 0
    alpha = adapter.infer_alpha(model, Image.fromarray(rgb))
    if alpha.shape != rgba.shape[:2] or not np.isfinite(alpha).all() or alpha.min() < 0 or alpha.max() > 1:
        raise ValueError("Invalid background alpha result")
    return alpha


def remove_background(context, parameters):
    """Write masks or apply them directly to byte sequence frames."""
    key = parameters["model"]
    if key not in BACKGROUND_MODELS:
        raise ValueError(f"Unknown background removal model: {key}")
    context.progress(0.02, "Starting Environment")
    context.check_cancelled()
    count = len(parameters["inputs"])
    context.progress(0.12, "Loading {model}", model=key)
    model = context.resource("model_manager").get_session(key, parameters["device"])
    adapter = model_adapter(key)
    context.check_cancelled()
    context.progress(0.35, "Removing background")
    return_rgba = parameters.get("return_rgba", False)
    name = "rgba" if return_rgba else "alpha"
    with npy_output(context, name) as output:
        for frame in job_frames(context, parameters, progress_start=0.35):
            alpha = np.asarray(infer_mask(model, adapter, frame), dtype=np.float32)
            context.check_cancelled()
            if return_rgba:
                pixels = frame.copy()
                pixels[..., 3] = np.floor(frame[..., 3] * alpha + 0.5)
            else:
                pixels = alpha
            write_frame(output, pixels, count)
    context.progress(1.0, "Image background is removed")
    return {name: f"{name}.npy"}


def resize_float(pixels, size):
    """Resize float channels independently with Lanczos filtering."""
    output = np.empty((size[1], size[0], pixels.shape[2]), dtype=np.float32)
    for index, channel in enumerate(pixels.transpose(2, 0, 1)):
        output[..., index] = Image.fromarray(channel).resize(size, Image.Resampling.LANCZOS)
    return np.clip(output, 0, 1, out=output)


def restore_shadow_chroma(rgb, source):
    """Keep model luma and borrow chroma from near-neutral HDR input shadows."""
    # Bright HDR peaks can squeeze gray textures into the model's darkest codes.
    peak = source.max(axis=-1)
    saturation = np.ptp(source, axis=-1) / np.maximum(peak, 1e-6)
    weight = np.clip((.12 - peak) / .08, 0, 1) * np.clip((.35 - saturation) / .25, 0, 1)
    if not weight.any():
        return
    weight = weight * weight * (3 - 2 * weight)

    def enlarge(channel):
        return np.asarray(Image.fromarray(channel).resize(rgb.shape[1::-1], Image.Resampling.BILINEAR))

    luma = np.array([.2126, .7152, .0722], np.float32)
    source_y = source @ luma
    model_y = rgb @ luma
    blend = enlarge(weight)
    for index in range(3):
        # Weight before interpolation so colorful neighbors cannot bleed into gray.
        chroma = enlarge(weight * (source[..., index] - source_y))
        rgb[..., index] += chroma + blend * (model_y - rgb[..., index])
    np.clip(rgb, 0, 1, out=rgb)


def upscale_frame(context, model, adapter, tile_border, frame):
    """Infer RGB and resize the original alpha at the same output resolution."""
    linear = frame.dtype == np.float32
    height, width = frame.shape[:2]
    source = frame[..., :3] if linear else Image.fromarray(frame)
    prediction = adapter.infer(
        model, source, cancel_check=context.check_cancelled,
        tile_border=tile_border,
    )
    context.check_cancelled()
    size = width * 2, height * 2
    if linear:
        rgb = resize_float(prediction, size)
        del prediction
        restore_shadow_chroma(rgb, source)
        alpha = resize_float(frame[..., 3:4], size)
        return np.concatenate((rgb, alpha), axis=2)
    prediction = prediction.resize(size, Image.Resampling.LANCZOS)
    prediction.putalpha(source.getchannel("A").resize(size, Image.Resampling.LANCZOS))
    return prediction


def upscale(context, parameters):
    """Upscale each frame to twice its input dimensions."""
    key = parameters["model"]
    if key not in UPSCALE_MODELS:
        raise ValueError(f"Unknown upscale model: {key}")
    context.log(f"Upscale model: {key}")
    context.progress(0.02, "Preparing upscale input")
    context.check_cancelled()
    count = len(parameters["inputs"])

    context.progress(0.08, "Upscaling image")
    model = context.resource("model_manager").get_session(key, parameters["device"])
    adapter = model_adapter(key)
    tile_border = UPSCALE_MODELS[key].tile_border
    with npy_output(context, "upscale") as output:
        for frame in job_frames(context, parameters, progress_start=0.08):
            result = upscale_frame(context, model, adapter, tile_border, frame)
            write_frame(output, np.asarray(result, dtype=frame.dtype), count)
    context.progress(1.0, "Image upscale complete")
    return {"upscale": "upscale.npy"}
