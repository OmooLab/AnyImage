"""Prepare AI jobs and apply image edits on the Blender main thread."""

from pathlib import Path

import bpy

from ..ai_preferences import configured_device, configured_model
from ..preferences import addon_preferences
from ..runtime import JobOperator, model_available, require_environment, runtime
from ..server.model_catalog import DEFAULT_MODEL_KEYS, get_downloadable_model
from .animation import sequence_input_ready
from .color_image import save_float_png
from .hdr_image import save_hdr_image
from .image import load_image_edit_result
from .image_target import editable_image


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


def model_ready(model_property):
    model = configured_model(model_property, addon_preferences())
    return runtime.is_ready() and model_available(model)


def invoke_ai_setup_if_needed(operator, model_property):
    try:
        if not runtime.is_ready():
            return bpy.ops.anyimage.setup_ai_server("INVOKE_DEFAULT")
        model = configured_model(model_property, addon_preferences())
        if model_available(model):
            return None
        if model in DEFAULT_MODEL_KEYS:
            return bpy.ops.anyimage.download_required_models("INVOKE_DEFAULT")
        return bpy.ops.anyimage.download_model("INVOKE_DEFAULT", model=model)
    except RuntimeError as error:
        operator.report({"ERROR"}, str(error).removeprefix("Error: ").strip())
        return {"CANCELLED"}


def require_model(model_key):
    if not model_available(model_key):
        raise RuntimeError(f"Download {get_downloadable_model(model_key).label} first")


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
    """Check the input and selected model before starting an image edit."""

    def invoke(self, context, _event):
        image = editable_image(context)
        if not sequence_input_ready(self, image):
            return {"CANCELLED"}
        setup = invoke_ai_setup_if_needed(self, self.model_property)
        return setup if setup is not None else self.execute(context)
