"""Prepare AI jobs and apply image edits on the Blender main thread."""

from pathlib import Path

import bpy

from ..ai_preferences import configured_device, configured_model
from ..preferences import addon_preferences
from ..runtime import JobOperator, ai_status, model_files_installed, require_environment, runtime
from .animation import (
    animation_needs_save, commit_sequence, result_playback,
    publish_sequence, sequence_frame, sequence_output,
)
from .color_image import save_float_png
from .hdr_image import save_hdr_image
from .image import load_image_edit_result
from .image_input import save_ai_input
from .image_target import editable_ai_image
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

    _source = None
    _temporary = None

    def invoke(self, context, _event):
        if animation_needs_save(self, editable_ai_image(context)):
            return {"CANCELLED"}
        setup = invoke_ai_setup_if_needed(self)
        return setup if setup is not None else self.execute(context)

    def execute(self, context):
        image = editable_ai_image(context)
        if animation_needs_save(self, image):
            return {"CANCELLED"}
        if getattr(image, "source", None) == "MOVIE":
            status = bpy.ops.anyimage.extract_frames(after_extract=self.job_type)
            return {"FINISHED"} if "RUNNING_MODAL" in status else status
        return JobOperator.execute(self, context)

    def cleanup(self):
        if self._temporary:
            self._temporary.cleanup()
        self._temporary = self._image_target = self._source = None

    def prepare_frames(self, inputs):
        label = bpy.app.translations.pgettext_iface("Preparing frames")
        for index, path in enumerate(inputs):
            with sequence_frame(self._source, index) as image:
                save_ai_input(self.prepare_frame(image), path)
            yield (index + 1) / len(inputs), f"{label} {index + 1}/{len(inputs)}"

    def save_frames(self, path, operation, *, show_alpha=False):
        from PIL import Image

        target, source = self._image_target, self._source
        count = source["count"]
        frames = load_result_frames(path, count)
        target.validate_binding()
        result_playback(target.owner, source)
        label = bpy.app.translations.pgettext_iface("Saving frames")
        linear = source["format"].is_float
        extension = "exr" if linear else "png"
        with sequence_output(source, operation, extension=extension) as (directory, paths):
            for index, frame in enumerate(frames):
                pixels = self.result_frame(index, frame)
                if linear:
                    save_hdr_image(pixels, paths[index])
                else:
                    Image.fromarray(pixels).save(paths[index], compress_level=1)
                yield (index + 1) / count, f"{label} {index + 1}/{count}"
            timing = result_playback(target.owner, source)
            with publish_sequence(directory, paths) as first:
                commit_sequence(target, first, timing, show_alpha=show_alpha)
