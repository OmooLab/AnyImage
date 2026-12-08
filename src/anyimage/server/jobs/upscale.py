from ..media.frames import job_frames, npy_output, write_frame
from ..model_catalog import UPSCALE_MODELS
from ..models import model_adapter


def resize_float(pixels, size):
    """Resize float channels independently with Lanczos filtering."""
    import numpy as np
    from PIL import Image

    output = np.empty((size[1], size[0], pixels.shape[2]), dtype=np.float32)
    for index, channel in enumerate(pixels.transpose(2, 0, 1)):
        output[..., index] = Image.fromarray(channel).resize(size, Image.Resampling.LANCZOS)
    return np.clip(output, 0, 1, out=output)


def restore_shadow_chroma(rgb, source):
    """Keep model luma and borrow chroma from near-neutral HDR input shadows."""
    import numpy as np
    from PIL import Image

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
    import numpy as np
    from PIL import Image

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


def run(context, parameters):
    """Upscale each frame to twice its input dimensions."""
    import numpy as np

    key = parameters["model"]
    if key not in UPSCALE_MODELS:
        raise ValueError(f"Unknown upscale model: {key}")
    context.log(f"Upscale model: {key}")
    context.progress(0.02, "Preparing upscale input")
    context.check_cancelled()
    context.directory.mkdir(parents=True, exist_ok=True)
    count = len(parameters["inputs"])

    context.progress(0.08, "Upscaling image")
    model, _ = context.resource("model_manager").get_session(key, parameters["device"])
    adapter = model_adapter(key)
    tile_border = UPSCALE_MODELS[key].tile_border
    with npy_output(context, "upscale") as output:
        for frame in job_frames(context, parameters, progress_start=0.08):
            result = upscale_frame(context, model, adapter, tile_border, frame)
            write_frame(output, np.asarray(result, dtype=frame.dtype), count)
    context.progress(1.0, "Image upscale complete")
    return {"upscale": "upscale.npy"}
