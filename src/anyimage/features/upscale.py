from pathlib import Path

import bpy
import numpy as np

from ..preferences import addon_preferences
from ..runtime import runtime
from ..ai_preferences import configured_max_ai_input_size, configured_model
from ..common.ai import ImageEditJob, load_float_edit_result, load_result_frames, model_job_parameters
from ..common.animation import save_frames, sequence_frame, sequence_source
from ..common.hdr_image import is_hdr_source, source_encoded_rgba
from ..common.image import create_image_edit_result, image_size, image_rgba, is_animated_image
from ..common.image_input import edit_inputs, prepare_ai_input, save_ai_input
from ..common.image_target import ImageEditTarget, editable_image, push_edit_undo
from ..common.jobs import submit_failed

UPSCALE_FACTOR = 2


def upscale_output_size(size):
    width, height = size
    if width <= 0 or height <= 0:
        return None
    return width * UPSCALE_FACTOR, height * UPSCALE_FACTOR


def upscale_input_size_allowed(image, size, max_input_size):
    width, height = size
    if width <= 0 or height <= 0:
        return not is_animated_image(image)
    return max(width, height) < int(max_input_size)


def prepare_linear_upscale(image, rgba):
    """Fit the full linear RGB range into one sRGB model input."""
    from ..common.color_space import linear_rgb_to_srgb

    pixels = source_encoded_rgba(image, rgba)
    alpha = pixels[..., 3]
    if not np.isfinite(pixels).all() or alpha.min() < 0 or alpha.max() > 1:
        raise ValueError("HDR image contains invalid color or alpha values")
    rgb = pixels[..., :3]
    black = min(0.0, float(rgb.min()))
    span = max(1.0, float(rgb.max())) - black
    rgb -= black
    rgb /= span
    rgb[:] = linear_rgb_to_srgb(rgb)
    np.clip(rgb, 0, 1, out=rgb)
    return pixels, (black, span)


def restore_upscale_pixels(rgba, source_image, linear_range):
    from ..common.color_space import srgb_to_linear_rgb

    if linear_range is not None:
        if not (rgba.min() >= 0 and rgba.max() <= 1):
            raise ValueError("Invalid linear upscale result")
        black, span = linear_range
        rgba[..., :3] = srgb_to_linear_rgb(rgba[..., :3]) * span + black
    else:
        rgba = rgba.astype(np.float32) / 255
    if source_image.alpha_mode == "PREMUL" and not source_image.colorspace_settings.is_data:
        rgba[..., :3] *= rgba[..., 3:4]
    return rgba


def validate_upscale_result(rgba, linear, size):
    dtype = np.float32 if linear else np.uint8
    if not size or rgba.dtype != dtype or rgba.shape != (size[1], size[0], 4) or not rgba.size:
        raise ValueError("Invalid upscale result")


def load_upscale_result(source_image, output_path, directory, linear_range=None, *, output_size):
    """Restore the source color range and alpha representation."""
    output_path = Path(output_path)
    if not output_path.is_file():
        raise RuntimeError(f"Color result image does not exist: {output_path}")
    if linear_range is not None and (
        not source_image.is_float or source_image.colorspace_settings.name != "Linear Rec.709"
    ):
        raise RuntimeError("The source image color space changed during upscale")

    rgba = load_result_frames(output_path, 1)[0]
    validate_upscale_result(rgba, linear_range is not None, output_size)
    if not source_image.is_float:
        return create_image_edit_result(source_image, rgba.astype(np.float32) / 255)
    rgba = restore_upscale_pixels(rgba, source_image, linear_range)
    path = directory / ("result.exr" if linear_range is not None else "result.png")
    return load_float_edit_result(source_image, rgba, path)


def prepare_still(image, rgba, path):
    hdr = is_hdr_source(image, rgba)
    space = image.colorspace_settings
    if not hdr and image.is_float and image.is_dirty:
        alpha = rgba[..., 3]
        if alpha.min() < 0 or alpha.max() > 1:
            raise ValueError("HDR image contains invalid color or alpha values")
        if space.is_data or space.name in {"sRGB", "Linear Rec.709"}:
            hdr = bool(rgba[..., :3].min() < -1e-6)
    if hdr and space.name != "Linear Rec.709":
        raise ValueError("HDR upscale requires Linear Rec.709")
    if hdr:
        pixels, value_range = prepare_linear_upscale(image, rgba)
        save_ai_input(pixels, path)
        return value_range
    prepare_ai_input(image, rgba, as_bytes=True, path=path)
    return None


def upscale(target, *, on_done=None):
    """Return a Job that doubles the resolution and returns the edited object or shader texture node."""
    context = bpy.context
    try:
        parameters = _upscale_parameters(context)
        binding = ImageEditTarget.from_source(target, context.scene)
        max_input_size = configured_max_ai_input_size(context)
    except Exception as error:
        return submit_failed(error, on_done)
    return runtime.submit(_upscale(binding, parameters, max_input_size), on_done=on_done)


def _upscale_parameters(context):
    model = configured_model(Upscale.model_property, addon_preferences(context))
    return model_job_parameters(model)


def _upscale(target, parameters, max_input_size):
    image = target.image
    size = image_size(image)
    if not upscale_input_size_allowed(image, size, max_input_size):
        raise ValueError(bpy.app.translations.pgettext_rpt(
            "Image long edge must be smaller than Maximum AI Input Size ({size} px)"
        ).format(size=max_input_size))
    sequence = sequence_source(image, target.owner, size=size)
    with edit_inputs(parameters, sequence) as directory:
        inputs = parameters["inputs"]
        ranges = None
        if not sequence:
            linear_range = prepare_still(image, image_rgba(image), inputs[0])
        elif sequence["format"].is_float:
            ranges = yield from prepare_upscale_frames(sequence, inputs)
        result = yield from runtime.call("upscale_image", parameters)
        if sequence:
            frames = upscaled_frames(target.image, sequence, result.file("upscale"), ranges)
            yield from save_frames(target, sequence, frames, "upscale")
        else:
            output = load_upscale_result(
                target.image, result.file("upscale"), directory, linear_range, output_size=upscale_output_size(size),
            )
            target.commit(output, prepare_undo=True)
    push_edit_undo(Upscale.bl_label)
    return target.source


class Upscale(ImageEditJob, bpy.types.Operator):
    model_property = "upscale_model"
    bl_idname = "anyimage.upscale"
    bl_label = "Upscale"
    bl_description = "Upscale the image by 2x with an AI model"
    bl_options = set()
    starting_message = "Starting image upscale"

    @classmethod
    def poll(cls, context):
        image = editable_image(context)
        if image is None:
            return False
        try:
            size = image_size(image)
        except ValueError:
            return False
        return (
            (not is_hdr_source(image) or image.colorspace_settings.name == "Linear Rec.709")
            and upscale_input_size_allowed(image, size, configured_max_ai_input_size(context))
            and runtime.can_submit()
        )

    def bind(self, context):
        self._parameters = _upscale_parameters(context)
        self._target = ImageEditTarget.bind(context)
        self._max_input_size = configured_max_ai_input_size(context)

    def run(self):
        yield from _upscale(self._target, self._parameters, self._max_input_size)
        return "Image upscale complete"


def prepare_upscale_frames(source, inputs):
    label = bpy.app.translations.pgettext_iface("Preparing frames")
    ranges = []
    for index, path in enumerate(inputs):
        with sequence_frame(source, index) as image:
            pixels, value_range = prepare_linear_upscale(image, image_rgba(image))
            save_ai_input(pixels, path)
            ranges.append(value_range)
        yield (index + 1) / len(inputs), f"{label} {index + 1}/{len(inputs)}"
    return ranges


def upscaled_frames(image, source, path, ranges):
    size = upscale_output_size(source["size"])
    for index, frame in enumerate(load_result_frames(path, source["count"])):
        validate_upscale_result(frame, source["format"].is_float, size)
        yield restore_upscale_pixels(frame.copy(), image, ranges[index]) if ranges is not None else frame
