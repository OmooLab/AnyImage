"""Prepare recognition input and apply the predicted mask to the submitted colors."""

from dataclasses import dataclass
from pathlib import Path

import bpy
import numpy as np
from PIL import Image

from ..preferences import addon_preferences
from ..ai_preferences import configured_model
from ..common.ai import ImageEditJob, load_float_edit_result, load_result_frames, model_job_parameters
from ..common.hdr_image import is_hdr_source, source_encoded_rgba
from ..common.image import ImageFormat, byte_pixels, create_image_edit_result, image_rgba
from ..common.image_input import prepare_edit_inputs, build_hdr_recognition_rgba, prepare_ai_input
from ..common.animation import animation_source, frame_path, sequence_frame
from ..common.image_target import ImageEditTarget, editable_ai_image, push_edit_undo


def masked_rgba(source, alpha, fmt):
    if (alpha.dtype != np.float32 or alpha.shape != source.shape[:2]
            or not np.isfinite(alpha).all() or np.any((alpha < 0) | (alpha > 1))):
        raise RuntimeError("Invalid background alpha result")
    rgba = source.copy()
    opaque = 255 if source.dtype == np.uint8 else 1
    opacity = opaque if fmt.alpha_mode == "NONE" else source[..., 3]
    if source.dtype == np.uint8:
        rgba[..., 3] = np.floor(opacity * alpha + 0.5)
    else:
        rgba[..., 3] = opacity * alpha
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
        target.validate_binding()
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


class RemoveImageBackground(ImageEditJob, bpy.types.Operator):
    bl_idname = "anyimage.remove_image_background"
    bl_label = "Remove Background"
    bl_description = "Remove the image background with the selected AI model"
    bl_options = {"REGISTER"}
    job_type = "remove_background"
    starting_message = "Starting image background removal"

    _background_input = None

    def cleanup(self):
        self._background_input = None
        ImageEditJob.cleanup(self)

    @classmethod
    def poll(cls, context):
        from ..runtime import runtime

        return editable_ai_image(context) is not None and runtime.can_submit()

    def request(self, context):
        parameters = model_job_parameters(configured_model("background_model", addon_preferences(context)))
        self._image_target = ImageEditTarget.bind(context)
        image = self._image_target.image
        if image.source == "SEQUENCE":
            self._source = animation_source(image, self._image_target.owner)
        self._temporary = prepare_edit_inputs(parameters, self._source)
        if not self._source:
            self._background_input = BackgroundInput.prepare(image, image_rgba(image), path=parameters["inputs"][0])
        elif self._source["format"].is_float:
            yield from self.prepare_frames(parameters["inputs"])
        return parameters

    def prepare_frame(self, image):
        source = background_source(image, image_rgba(image))
        return byte_pixels(build_hdr_recognition_rgba(source, image.alpha_mode))

    def result_frame(self, index, mask):
        fmt = self._source["format"]
        if fmt.is_float:
            with sequence_frame(self._source, index) as image:
                rgba = background_source(image, image_rgba(image))
        else:
            with Image.open(frame_path(self._source, index)) as image:
                rgba = np.asarray(image.convert("RGBA"))
        return masked_rgba(rgba, mask, fmt)

    def response(self, _context, result):
        if self._source:
            yield from self.save_frames(result.file("alpha"), "removebg", show_alpha=True)
        else:
            self._background_input.apply(self._image_target, result.file("alpha"), prepare_undo=True)
        push_edit_undo(self.bl_label)
        return "Image background is removed"
