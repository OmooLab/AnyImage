from pathlib import Path
import tempfile

import bpy

from ..ai_preferences import configured_max_ai_input_size, configured_upscale_model
from ..server.model_catalog import UPSCALE_MODELS
from ..runtime import JobOperator
from ..common.ai import invoke_ai_setup_if_needed, model_job_parameters
from ..common.color_image import save_float_png
from ..common.hdr_image import is_hdr_source, save_hdr_image, source_encoded_rgba
from ..common.image import load_image_edit_result
from ..common.image_input import cleanup_image_input, prepare_ai_input, save_ai_input
from ..common.image_target import ImageEditTarget, editable_still_image

UPSCALE_FACTOR = 2


def upscale_output_size(image):
    width, height = (int(value) for value in getattr(image, "size", (0, 0)))
    if width <= 0 or height <= 0:
        return None
    return width * UPSCALE_FACTOR, height * UPSCALE_FACTOR


def upscale_input_size_allowed(image, max_input_size):
    width, height = (int(value) for value in getattr(image, "size", (0, 0)))
    if width <= 0 or height <= 0:
        return True
    return max(width, height) < int(max_input_size)


def prepare_linear_upscale(image, rgba):
    """Fit the full linear RGB range into one sRGB model input."""
    import numpy as np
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
    return save_ai_input(pixels), (black, span)


def load_upscale_result(source_image, output_path, linear_range=None):
    """Restore the source color range and alpha representation."""
    output_path = Path(output_path)
    if not output_path.is_file():
        raise RuntimeError(f"Color result image does not exist: {output_path}")
    if linear_range is not None and (
        not source_image.is_float or source_image.colorspace_settings.name != "Linear Rec.709"
    ):
        raise RuntimeError("The source image color space changed during upscale")
    if source_image.is_float:
        import numpy as np
        from PIL import Image

        with tempfile.TemporaryDirectory(prefix="anyimage-upscale-") as directory:
            if linear_range is not None:
                from ..common.color_space import srgb_to_linear_rgb

                rgba = np.load(output_path, allow_pickle=False)
                if not isinstance(rgba, np.ndarray):
                    rgba.close()
                    raise ValueError("Invalid linear upscale result")
                if (rgba.dtype != np.float32 or rgba.ndim != 3 or rgba.shape[2] != 4
                        or not rgba.size or not (rgba.min() >= 0 and rgba.max() <= 1)):
                    raise ValueError("Invalid linear upscale result")
                black, span = linear_range
                rgba[..., :3] = srgb_to_linear_rgb(rgba[..., :3]) * span + black
            else:
                with Image.open(output_path) as png:
                    rgba = np.asarray(png.convert("RGBA"), dtype=np.float32) / 255
            if source_image.alpha_mode == "PREMUL" and not source_image.colorspace_settings.is_data:
                rgba[..., :3] *= rgba[..., 3:4]
            if linear_range is not None:
                path = Path(directory) / "result.exr"
                save_hdr_image(rgba, path)
            else:
                path = Path(directory) / "result.png"
                save_float_png(rgba, path)
            image = load_image_edit_result(path, source_image)
            try:
                image.pack()
                return image
            except Exception:
                bpy.data.images.remove(image)
                raise
    return load_image_edit_result(output_path, source_image)


def apply_upscale_result(target, path, linear_range=None):
    target.validate_binding()
    result = load_upscale_result(target.image, path, linear_range)
    return target.commit(result, prepare_undo=True)


class UpscaleImage(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.upscale_image"
    bl_label = "Upscale"
    bl_description = "Upscale the image by 2x with an AI model"
    bl_options = set()
    job_type = "upscale_image"
    starting_message = "Starting image upscale"

    _input_path = None
    _linear_range = None

    @classmethod
    def poll(cls, context):
        from ..runtime import runtime

        image = editable_still_image(context)
        return (
            image is not None
            and (not is_hdr_source(image) or image.colorspace_settings.name == "Linear Rec.709")
            and upscale_input_size_allowed(image, configured_max_ai_input_size(context))
            and runtime.can_submit()
        )

    def invoke(self, context, _event):
        setup_result = invoke_ai_setup_if_needed(self)
        if setup_result is not None:
            return setup_result
        return self.execute(context)

    def request(self, context):
        self._model = configured_upscale_model(context)
        parameters = model_job_parameters(self._model)
        max_input_size = configured_max_ai_input_size(context)
        self._image_target, rgba = ImageEditTarget.capture(context)
        source_image = self._image_target.image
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
        if not upscale_input_size_allowed(source_image, max_input_size):
            raise ValueError(bpy.app.translations.pgettext_rpt(
                "Image long edge must be smaller than Maximum AI Input Size ({size} px)"
            ).format(size=max_input_size))
        self._linear_range = None
        if hdr:
            self._input_path, self._linear_range = prepare_linear_upscale(source_image, rgba)
        else:
            self._input_path = prepare_ai_input(source_image, rgba)
        return {
            **parameters,
            "input": str(self._input_path),
            "max_input_size": max_input_size,
            "linear_hdr": hdr,
        }

    def response(self, _context, result):
        apply_upscale_result(self._image_target, result.file("upscale"), self._linear_range)
        if "FINISHED" not in bpy.ops.ed.undo_push(message="Upscale"):
            raise RuntimeError("Unable to create the Upscale Undo step")
        model_label = UPSCALE_MODELS[self._model].label
        return bpy.app.translations.pgettext_iface("Image is upscaled with {model}").format(model=model_label)

    def cleanup(self):
        cleanup_image_input(self._input_path)
        self._image_target = None
