"""Prepare AI jobs and apply image edits on the Blender main thread."""

from pathlib import Path

import bpy

from ..ai_preferences import configured_device, configured_model
from ..preferences import addon_preferences
from ..runtime import JobOperator, ai_status, model_files_installed, require_environment, runtime
from .animation import (
    animation_needs_save, animation_source, commit_sequence, extract_frames, result_playback, sequence_output,
)
from .color_image import save_float_png
from .hdr_image import save_hdr_image
from .image import load_image_edit_result
from .image_target import editable_ai_image, push_edit_undo
from ..server import model_catalog as shared_model_catalog


def load_result_frames(path, count):
    import numpy as np

    try:
        array = np.load(path, mmap_mode="r" if count > 1 else None, allow_pickle=False)
    except (OSError, ValueError, EOFError) as error:
        raise RuntimeError(f"Unable to read the {Path(path).stem} result") from error
    if not isinstance(array, np.ndarray):
        array.close()
        raise RuntimeError(f"Invalid {Path(path).stem} result")
    if not array.ndim or array.shape[0] != count:
        raise RuntimeError("Unexpected sequence result")
    return array


def load_float_edit_result(source, rgba, path):
    if path.suffix == ".exr":
        save_hdr_image(rgba, path)
    else:
        save_float_png(rgba, path)
    return load_image_edit_result(path, source)


def ai_ready():
    return ai_status()["ready"]


def invoke_ai_setup_if_needed(operator):
    status = ai_status()
    if status["ready"]:
        return None
    try:
        if status["environment_ready"]:
            return bpy.ops.anyimage.download_required_models("INVOKE_DEFAULT")
        return bpy.ops.anyimage.setup_ai_server("INVOKE_DEFAULT")
    except RuntimeError as error:
        operator.report({"ERROR"}, str(error).removeprefix("Error: ").strip())
        return {"CANCELLED"}


def require_model(model_key):
    model = shared_model_catalog.DOWNLOADABLE_MODELS.get(model_key)
    if model is None:
        raise RuntimeError(f"Unknown model: {model_key}")
    errors = runtime.resource("model_manager").get("validation_errors", {})
    if errors.get(model_key) or not model_files_installed(runtime.root(), model):
        raise RuntimeError(f"Download {model.label} first")


def model_job_parameters(model):
    require_environment()
    require_model(model)
    return {"model": model, "device": configured_device()}


def geometry_job_parameters(context):
    preferences = addon_preferences(context)
    model = configured_model("geometry_model", preferences)
    parameters = model_job_parameters(model)
    parameters["resolution_level"] = int(getattr(preferences, "geometry_resolution_level", 3))
    if model == "MOGE3_VITL":
        parameters["refine_steps"] = int(getattr(preferences, "geometry_refine_steps", 1))
    return parameters


class ImageEditJob(JobOperator):
    """Run an image edit on a still, or prepare and commit a sequence one frame at a time."""

    def invoke(self, context, _event):
        if animation_needs_save(self, editable_ai_image(context)):
            return {"CANCELLED"}
        setup = invoke_ai_setup_if_needed(self)
        return setup if setup is not None else self.execute(context)

    def prepare_sequence(self, target, *, size=None):
        if target.image.source == "MOVIE":
            yield from extract_frames(target, animation_source(target.image, target.owner, size=size))
            push_edit_undo("Extract Frames")
        if target.image.source == "SEQUENCE":
            return animation_source(target.image, target.owner, size=size)

    def save_frames(self, target, source, frames, operation, *, show_alpha=False):
        from PIL import Image

        count = source["count"]
        target.validate_binding()
        result_playback(target.owner, source)
        label = bpy.app.translations.pgettext_iface("Saving frames")
        linear = source["format"].is_float
        extension = "exr" if linear else "png"
        with sequence_output(source, operation, extension=extension) as paths:
            for index, (path, pixels) in enumerate(zip(paths, frames, strict=True)):
                if linear:
                    save_hdr_image(pixels, path)
                else:
                    Image.fromarray(pixels).save(path, compress_level=1)
                yield (index + 1) / count, f"{label} {index + 1}/{count}"
            timing = result_playback(target.owner, source)
            commit_sequence(target, paths[0], timing, show_alpha=show_alpha)
