from pathlib import Path

import bpy
import numpy as np
from PIL import Image

from ..ai_preferences import configured_max_ai_input_size, configured_upscale_model
from ..server.model_catalog import UPSCALE_MODELS
from ..common.ai import execute_edit, invoke_edit, load_result_frames, model_job_parameters, push_edit_undo
from ..common.color_image import save_float_png
from ..common.hdr_image import is_hdr_source, save_hdr_image, source_encoded_rgba
from ..common.animation import animation_source, commit_sequence, image_size, result_playback, sequence_path, sequence_frame, sequence_output
from ..common.image import image_rgba, is_animated_image, load_image_edit_result
from ..common.image_input import prepare_edit_inputs, prepare_ai_input, save_ai_input
from ..common.image_target import ImageEditTarget, editable_ai_image
from ..runtime import JobOperator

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
        from ..common.image import create_image_edit_result

        pixels = rgba[::-1].astype(np.float32) / 255
        return create_image_edit_result(source_image, pixels.ravel(), rgba.shape[1::-1])

    rgba = restore_upscale_pixels(rgba, source_image, linear_range)
    if linear_range is not None:
        path = directory / "result.exr"
        save_hdr_image(rgba, path)
    else:
        path = directory / "result.png"
        save_float_png(rgba, path)
    return load_image_edit_result(path, source_image)


class UpscaleImage(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.upscale_image"
    bl_label = "Upscale"
    bl_description = "Upscale the image by 2x with an AI model"
    bl_options = set()
    job_type = "upscale_image"
    starting_message = "Starting image upscale"
    _source = None
    _temporary = None
    _ranges = None

    @classmethod
    def poll(cls, context):
        from ..runtime import runtime

        image = editable_ai_image(context)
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

    def invoke(self, context, _event):
        return invoke_edit(self, context)

    def execute(self, context):
        return execute_edit(self, context)

    def cleanup(self):
        if self._temporary:
            self._temporary.cleanup()
        self._temporary = self._image_target = self._source = None
        self._ranges = None

    def request(self, context):
        self._model = configured_upscale_model(context)
        parameters = model_job_parameters(self._model)
        max_input_size = configured_max_ai_input_size(context)
        self._image_target = ImageEditTarget.bind(context)
        image = self._image_target.image
        size = image_size(image)
        if not upscale_input_size_allowed(image, size, max_input_size):
            raise ValueError(bpy.app.translations.pgettext_rpt(
                "Image long edge must be smaller than Maximum AI Input Size ({size} px)"
            ).format(size=max_input_size))
        self._output_size = upscale_output_size(size)
        self._ranges = []
        if image.source == "SEQUENCE":
            self._source = animation_source(image, self._image_target.owner, size=size)
        self._temporary = prepare_edit_inputs(parameters, self._source)
        if not self._source:
            self._ranges.append(self.prepare_still(image, image_rgba(image), parameters["inputs"][0]))
        elif self._source["format"].is_float:
            yield from self.prepare_frames(parameters["inputs"])
        return parameters

    def prepare_still(self, source_image, rgba, path):
        hdr = is_hdr_source(source_image, rgba)
        space = source_image.colorspace_settings
        if not hdr and source_image.is_float and source_image.is_dirty:
            alpha = rgba[..., 3]
            if alpha.min() < 0 or alpha.max() > 1:
                raise ValueError("HDR image contains invalid color or alpha values")
            if space.is_data or space.name in {"sRGB", "Linear Rec.709"}:
                hdr = bool(rgba[..., :3].min() < -1e-6)
        if hdr and space.name != "Linear Rec.709":
            raise ValueError("HDR upscale requires Linear Rec.709")
        if hdr:
            pixels, value_range = prepare_linear_upscale(source_image, rgba)
            save_ai_input(pixels, path)
            return value_range
        prepare_ai_input(source_image, rgba, as_bytes=True, path=path)
        return None

    def prepare_frames(self, inputs):
        label = bpy.app.translations.pgettext_iface("Preparing frames")
        for index, path in enumerate(inputs):
            with sequence_frame(self._source, index) as image:
                pixels, value_range = prepare_linear_upscale(image, image_rgba(image))
                self._ranges.append(value_range)
                np.save(path, pixels, allow_pickle=False)
            yield (index + 1) / len(inputs), f"{label} {index + 1}/{len(inputs)}"

    def response(self, _context, result):
        if self._source:
            yield from self.save_frames(result)
        else:
            target = self._image_target
            target.validate_binding()
            image = load_upscale_result(
                target.image, result.file("upscale"), Path(self._temporary.name), self._ranges[0],
                output_size=self._output_size,
            )
            target.commit(image, prepare_undo=True)
        push_edit_undo(self.bl_label)
        model_label = UPSCALE_MODELS[self._model].label
        return bpy.app.translations.pgettext_iface("Image is upscaled with {model}").format(model=model_label)

    def save_frames(self, result):
        target, source = self._image_target, self._source
        count = source["count"]
        label = bpy.app.translations.pgettext_iface("Saving frames")

        frames = load_result_frames(result.file("upscale"), count)
        target.validate_binding()
        result_playback(target.owner, source)
        linear = source["format"].is_float
        extension = "exr" if linear else "png"
        with sequence_output(source, "upscale", extension=extension) as directory:
            for index, frame in enumerate(frames):
                validate_upscale_result(frame, linear, self._output_size)
                path = sequence_path(directory, source, index, extension)
                if linear:
                    pixels = restore_upscale_pixels(frame.copy(), target.image, self._ranges[index])
                    save_hdr_image(pixels, path)
                else:
                    Image.fromarray(frame).save(path, compress_level=1)
                yield (index + 1) / count, f"{label} {index + 1}/{count}"
            timing = result_playback(target.owner, source)
            commit_sequence(target, sequence_path(directory, source, 0, extension), timing)
