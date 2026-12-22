"""Prepare recognition input and apply the predicted mask to the submitted colors."""

from dataclasses import dataclass
from pathlib import Path

import bpy
import numpy as np

from ..preferences import addon_preferences
from ..runtime import runtime
from ..ai_preferences import configured_model
from ..common.ai import ImageEditJob, load_float_edit_result, load_result_frames, model_job_parameters
from ..common.hdr_image import is_hdr_source, source_encoded_rgba
from ..common.image import ImageFormat, byte_pixels, create_image_edit_result, image_rgba
from ..common.image_input import edit_inputs, build_hdr_recognition_rgba, prepare_ai_input, save_ai_input
from ..common.animation import save_frames, sequence_frame, sequence_source
from ..common.image_target import ImageEditTarget, editable_image, push_edit_undo
from ..common.jobs import submit_failed


def masked_rgba(source, alpha, fmt):
    if (alpha.dtype != np.float32 or alpha.shape != source.shape[:2]
            or not np.isfinite(alpha).all() or np.any((alpha < 0) | (alpha > 1))):
        raise RuntimeError("Invalid background alpha result")
    rgba = source.copy()
    rgba[..., 3] = alpha if fmt.alpha_mode == "NONE" else source[..., 3] * alpha
    if fmt.is_float and fmt.alpha_mode == "PREMUL":
        opacity = source[..., 3:4]
        rgba[..., :3] *= np.where(opacity > 0, opacity, 1) * alpha[..., None]
    return rgba


def background_source(image, rgba):
    if image.colorspace_settings.is_data:
        raise RuntimeError("HDR background removal requires a color image with opacity alpha")
    source = source_encoded_rgba(image, rgba)
    if not np.isfinite(source).all() or np.any((source[..., 3] < 0) | (source[..., 3] > 1)):
        raise RuntimeError("HDR image contains invalid color or alpha values")
    return source


@dataclass
class BackgroundInput:
    """Keep the submitted pixels for applying the predicted opacity."""

    rgba: np.ndarray
    image_format: ImageFormat
    path: Path
    hdr: bool = False

    @classmethod
    def prepare(cls, image, rgba, *, path):
        source = rgba
        if image.is_float:
            if image.source not in {"FILE", "GENERATED"}:
                raise RuntimeError("HDR background removal requires a file or generated image")
            source = background_source(image, rgba)
        path = prepare_ai_input(image, rgba, source_rgba=source, as_bytes=True, path=path)
        return cls(source, ImageFormat.capture(image), path, is_hdr_source(image, rgba))

    def apply(self, target, alpha_path, *, prepare_undo=False):
        image = target.image
        alpha = load_result_frames(alpha_path, 1)[0]
        fmt = self.image_format
        rgba = masked_rgba(self.rgba, alpha, fmt)
        if fmt.is_float:
            path = self.path.with_name("color.exr" if self.hdr else "color.png")
            result = load_float_edit_result(image, rgba, path)
        else:
            result = create_image_edit_result(image, rgba)
        return target.commit(result, prepare_undo=prepare_undo, show_alpha=True)


def remove_bg(target, *, on_done=None):
    """Return a Job whose result is the edited object or shader texture node.

    Pass an Image Empty, an object with a textured active material, or an
    Image Texture or Environment Texture node. Object edits isolate shared
    materials. Node edits affect all users of that node.
    """
    context = bpy.context
    try:
        parameters = _background_parameters(context)
        binding = ImageEditTarget.from_source(target, context.scene)
    except Exception as error:
        return submit_failed(error, on_done)
    return runtime.submit(_remove_bg(binding, parameters), on_done=on_done)


def _background_parameters(context):
    model = configured_model(RemoveBg.model_property, addon_preferences(context))
    return model_job_parameters(model)


def _remove_bg(target, parameters):
    image = target.image
    sequence = sequence_source(image, target.owner)
    with edit_inputs(parameters, sequence):
        inputs = parameters["inputs"]
        if not sequence:
            background_input = BackgroundInput.prepare(image, image_rgba(image), path=inputs[0])
        elif sequence["format"].is_float:
            yield from prepare_background_frames(sequence, inputs)
        else:
            parameters["return_rgba"] = True
        result = yield from runtime.call("remove_bg", parameters)
        if sequence:
            yield from save_frames(target, sequence, masked_frames(sequence, result), "removebg", show_alpha=True)
        else:
            background_input.apply(target, result.file("alpha"), prepare_undo=True)
    push_edit_undo(RemoveBg.bl_label)
    return target.source


class RemoveBg(ImageEditJob, bpy.types.Operator):
    model_property = "background_model"
    bl_idname = "anyimage.remove_bg"
    bl_label = "Remove Background"
    bl_description = "Remove the image background with the selected AI model"
    bl_options = {"REGISTER"}
    starting_message = "Starting image background removal"

    @classmethod
    def poll(cls, context):
        return editable_image(context) is not None and runtime.can_submit()

    def bind(self, context):
        self._parameters = _background_parameters(context)
        self._target = ImageEditTarget.bind(context)

    def run(self):
        yield from _remove_bg(self._target, self._parameters)
        return "Image background is removed"


def prepare_background_frames(source, inputs):
    label = bpy.app.translations.pgettext_iface("Preparing frames")
    for index, path in enumerate(inputs):
        with sequence_frame(source, index) as image:
            rgba = background_source(image, image_rgba(image))
            save_ai_input(byte_pixels(build_hdr_recognition_rgba(rgba, image.alpha_mode)), path)
        yield (index + 1) / len(inputs), f"{label} {index + 1}/{len(inputs)}"


def masked_frames(source, result):
    fmt = source["format"]
    if not fmt.is_float:
        frames = load_result_frames(result.file("rgba"), source["count"])
        width, height = source["size"]
        if frames.dtype != np.uint8 or frames.shape[1:] != (height, width, 4):
            raise RuntimeError("Invalid background RGBA result")
        yield from frames
        return
    for index, mask in enumerate(load_result_frames(result.file("alpha"), source["count"])):
        with sequence_frame(source, index) as image:
            rgba = background_source(image, image_rgba(image))
        yield masked_rgba(rgba, mask, fmt)
