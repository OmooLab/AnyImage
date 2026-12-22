"""Prepare AI jobs and apply image edits on the Blender main thread."""

from pathlib import Path

import bpy

from ..ai_preferences import configured_device, configured_max_ai_input_size, configured_model
from ..preferences import addon_preferences
from ..runtime import JobOperator, model_available, require_environment, runtime
from .animation import sequence_input_ready
from .color_image import color_compensation, save_float_png
from .conversion import validate_conversion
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


def model_ready(model):
    return runtime.is_ready() and model_available(model)


def invoke_ai_setup_if_needed(operator, model):
    if not runtime.is_ready():
        try:
            return bpy.ops.anyimage.setup_ai_server("INVOKE_DEFAULT")
        except RuntimeError as error:
            operator.report({"ERROR"}, str(error).removeprefix("Error: ").strip())
            return {"CANCELLED"}
    try:
        require_model(model)
    except RuntimeError as error:
        operator.report({"WARNING"}, str(error))
        return {"CANCELLED"}


def require_model(model_key):
    if not model_available(model_key):
        raise RuntimeError(bpy.app.translations.pgettext_rpt(
            "Download the selected model in Preferences > Add-ons > Any Image > AI."
        ))


def model_job_parameters(model):
    require_environment()
    require_model(model)
    return {"model": model, "device": configured_device()}


def geometry_job_parameters(context, model=None):
    preferences = addon_preferences(context)
    if model is None:
        model = configured_model("geometry_model", preferences)
    parameters = model_job_parameters(model)
    parameters["resolution_level"] = int(getattr(preferences, "geometry_resolution_level", 3))
    if model == "MOGE3_VITL":
        parameters["refine_steps"] = int(getattr(preferences, "geometry_refine_steps", 1))
    return parameters


def bind_geometry_conversion(context, source):
    """Bind depth, relief and panorama inputs without reading image pixels."""
    validate_conversion(context.scene, context.view_layer, source)
    return dict(
        scene=context.scene,
        view_layer=context.view_layer,
        source=source,
        scene_frame=context.scene.frame_current,
        compensation=color_compensation(context.scene),
        parameters=geometry_job_parameters(context),
        max_input_size=configured_max_ai_input_size(context),
    )


class ImageEditJob(JobOperator):
    """Check the input and selected model before starting an image edit."""

    def invoke(self, context, _event):
        image = editable_image(context)
        if not sequence_input_ready(self, image):
            return {"CANCELLED"}
        setup = invoke_ai_setup_if_needed(self, configured_model(self.model_property))
        return setup if setup is not None else self.execute(context)
