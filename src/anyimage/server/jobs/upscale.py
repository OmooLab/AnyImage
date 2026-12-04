from ..media.input import DEFAULT_MAX_AI_INPUT_SIZE, limit_image, limited_image_size, load_ai_input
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


def run(context, parameters):
    """Upscale one image to twice its size and preserve its alpha."""
    import numpy as np
    from PIL import Image

    context.log(
        f"Upscale model: {parameters['model']}; "
        f"maximum AI input size: "
        f"{parameters.get('max_input_size', DEFAULT_MAX_AI_INPUT_SIZE)} px"
    )
    context.progress(0.02, "Preparing upscale input")
    context.check_cancelled()
    context.directory.mkdir(parents=True, exist_ok=True)
    context.progress(0.08, "Upscaling image")
    if parameters["model"] not in UPSCALE_MODELS:
        raise ValueError(f"Unknown upscale model: {parameters['model']}")
    maximum = parameters.get("max_input_size", DEFAULT_MAX_AI_INPUT_SIZE)
    linear_hdr = parameters.get("linear_hdr", False)
    if linear_hdr:
        rgba = load_ai_input(parameters["input"])
        size = limited_image_size(rgba.shape[1::-1], maximum)
        if size != rgba.shape[1::-1]:
            rgba = resize_float(rgba, size)
        source = rgba[..., :3]
    else:
        source = Image.fromarray(load_ai_input(parameters["input"], as_bytes=True))
        source = limit_image(source, maximum)
        size = source.size
    model, _load_ms = context.resource("model_manager").get_session(
        parameters["model"], parameters["device"],
    )
    prediction = model_adapter(parameters["model"]).infer(
        model, source, cancel_check=context.check_cancelled,
        tile_border=UPSCALE_MODELS[parameters["model"]].tile_border,
    )
    size = (size[0] * 2, size[1] * 2)
    context.check_cancelled()
    if linear_hdr:
        filename = "upscale.npy"
        rgb = resize_float(prediction, size)
        del prediction
        restore_shadow_chroma(rgb, source)
        alpha = resize_float(rgba[..., 3:4], size)
        np.save(context.directory / filename, np.concatenate((rgb, alpha), axis=2), allow_pickle=False)
    else:
        filename = "upscale.png"
        prediction = prediction.resize(size, Image.Resampling.LANCZOS)
        prediction.putalpha(source.getchannel("A").resize(size, Image.Resampling.LANCZOS))
        prediction.save(context.directory / filename, format="PNG", compress_level=1)
    context.progress(1.0, "Image upscale complete")
    return {"upscale": filename}
