"""Convert one image Selection into a Cutout Shape."""

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import bpy

from ...ai_preferences import configured_max_ai_input_size, cutout_model
from ...properties import (
    cutout_alpha_threshold_property,
    cutout_fine_outline_property,
    cutout_edge_length_property,
)
from ...runtime import JobOperator, runtime
from ...common.viewport import report_image_edit_exception
from ...common.image_input import prepare_ai_input
from ...common.jobs import submit_failed
from ...common.ai import model_ready, invoke_ai_setup_if_needed, geometry_job_parameters
from ...common.depth_geometry import load_geometry_image
from .object import CutoutSource, CutoutTarget, create_cutout_shape
from .operators import (
    Cutout, CutoutGesture as SharedCutoutGesture,
    bind_cutout, cutout_mode, cutout_selection_path, flat_and_solid_buttons, local_cutout_job,
    open_shape_pie, read_image_selection,
)
from .shape import CUTOUT_NODE_GROUP_NAMES, DEPTH_CUTOUT_SHAPES

_HIDDEN = {"HIDDEN", "SKIP_SAVE"}


def cutout(source, points=None, *, shape: Literal["FLAT", "SOLID", "DEPTH_SOLID", "DEPTH_SYMMETRY"] = "FLAT",
           mode: Literal["BALLOON", "SHELL"] = "BALLOON", edge_length=None,
           alpha_threshold=None, fine_outline=None, generate_normal=None, model=None, on_done=None):
    """Return a Job that creates a mesh from an Image Empty.

    Use the full current frame and its alpha, or pass at least three (x, y)
    pixel coordinates from the top left. Omitted tool settings use the scene.
    DEPTH_SOLID and DEPTH_SYMMETRY always request normals. For FLAT and SOLID,
    generate_normal defaults to the scene setting when AI is ready. Pass an
    installed MoGe model key from ai_status() to override the tool for this job.
    """
    context = bpy.context
    try:
        if generate_normal is not None and not isinstance(generate_normal, bool):
            raise TypeError("generate_normal must be a boolean")
        inputs = bind_cutout(
            context, source, points, CUTOUT_NODE_GROUP_NAMES, shape=shape, mode=mode, edge_length=edge_length,
            alpha_threshold=alpha_threshold, fine_outline=fine_outline,
        )
        settings = context.scene.anyimage_settings
        depth = shape in DEPTH_CUTOUT_SHAPES
        normal = settings.cutout_generate_normal if generate_normal is None else generate_normal
        selected = cutout_model(context, model) if depth or normal or model is not None else None
        if not depth and normal and generate_normal is None and model is None:
            normal = model_ready(selected)
        if depth or normal:
            steps = create_ai_cutout(
                **inputs, parameters=geometry_job_parameters(context, selected),
                max_input_size=configured_max_ai_input_size(context),
            )
        else:
            steps = local_cutout_job(**inputs)
    except Exception as error:
        return submit_failed(error, on_done)
    return runtime.submit(steps, on_done=on_done)


def create_ai_cutout(*, target, source, path, shape, mode, edge_length, alpha_threshold, fine_outline,
                     parameters, max_input_size, report=None, prepared=None):
    """Generate geometry textures and return the finished Blender object."""
    rgba, selection = prepared or read_image_selection(source, path, alpha_threshold, target.scene_frame)
    del prepared
    cutout = CutoutSource.capture(source, selection.bounds, rgba, target.compensation)
    left, top, right, bottom = selection.bounds
    with TemporaryDirectory(prefix="anyimage-input-", ignore_cleanup_errors=True) as folder:
        input_path = prepare_ai_input(
            source.data, rgba, bounds=selection.bounds,
            path=Path(folder) / "input.npy", max_input_size=max_input_size,
        )
        del rgba, source
        parameters = {
            **parameters,
            "input": str(input_path),
            "output_size": (right - left, bottom - top),
            "generate_depth": shape in DEPTH_CUTOUT_SHAPES,
        }

        result = yield from runtime.call("generate_cutout_artifacts", parameters)

    normal_image = None
    depth_image = None
    try:
        normal_image = load_geometry_image(result.file("object_normal"), f"{cutout.image_name}_normal.png")
    except (FileNotFoundError, RuntimeError):
        pass
    try:
        intrinsics = None
        if shape in DEPTH_CUTOUT_SHAPES:
            intrinsics = result.value["intrinsics"]
            depth_image = load_geometry_image(
                result.file("depth"), f"{cutout.image_name}_depth.exr", packed_alpha=True, pack=False,
            )
        obj = create_cutout_shape(
            target, cutout, shape, edge_length, selection,
            depth_image=depth_image, intrinsics=intrinsics,
            normal_image=normal_image, alpha_threshold=alpha_threshold,
            fine_outline=fine_outline, mode=mode, report=report,
        )
        if normal_image is None and report is not None:
            report({"WARNING"}, "The normal texture is missing; the shape was created without it")
    except Exception:
        for image in (normal_image, depth_image):
            if image is not None and image.users == 0:
                bpy.data.images.remove(image, do_unlink=True)
        raise
    return obj


class CutoutAI(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.cutout_ai"
    bl_label = "Cutout Selection to Shape"
    bl_description = "Build the image selection as a Cutout shape"
    bl_options = {"INTERNAL"}
    starting_message = "Generating Cutout artifacts"

    source_object_name: bpy.props.StringProperty(options=_HIDDEN)
    selection_path_json: bpy.props.StringProperty(options=_HIDDEN)
    shape: bpy.props.StringProperty(default="SOLID", options=_HIDDEN)
    model: bpy.props.StringProperty(options=_HIDDEN)
    gesture: bpy.props.StringProperty(default="LASSO", options=_HIDDEN)
    edge_length: cutout_edge_length_property(options=_HIDDEN)
    alpha_threshold: cutout_alpha_threshold_property()
    fine_outline: cutout_fine_outline_property()

    _selection = None

    def invoke(self, context, event):
        try:
            model = cutout_model(context, self.model or None)
            # An immediately runnable selection can warn before opening AI setup.
            if not runtime.jobs:
                self._source, self._path = cutout_selection_path(self, CUTOUT_NODE_GROUP_NAMES)
                self._selection = read_image_selection(
                    self._source, self._path, self.alpha_threshold, context.scene.frame_current,
                )
        except (OSError, RuntimeError, TypeError, ValueError) as error:
            report_image_edit_exception(self, error)
            return {"CANCELLED"}
        setup = invoke_ai_setup_if_needed(self, model)
        if setup is not None:
            return setup
        return self.execute(context)

    def bind(self, context):
        model = cutout_model(context, self.model or None)
        if self._selection is None:
            self._source, self._path = cutout_selection_path(self, CUTOUT_NODE_GROUP_NAMES)
        self._inputs = dict(
            target=CutoutTarget.bind(context, self._source), source=self._source, path=self._path,
            parameters=geometry_job_parameters(context, model), max_input_size=configured_max_ai_input_size(context),
            shape=self.shape, mode=cutout_mode(self.gesture), edge_length=self.edge_length,
            alpha_threshold=self.alpha_threshold, fine_outline=self.fine_outline,
        )

    def run(self):
        task = create_ai_cutout(**self._inputs, prepared=self._selection, report=self.report)
        self._selection = None
        yield from task
        return f"{self._inputs['shape'].replace('_', ' ').title()} is ready"


class CutoutGesture(SharedCutoutGesture):
    bl_idname = "anyimage.cutout_gesture"
    bl_label = "Start Cutout Selection"

    @staticmethod
    def show_shape_menu(context, event, source_object, selection_path, *, gesture="LASSO"):
        buttons = None
        model = cutout_model(context)
        if model_ready(model):
            basic = CutoutAI if context.scene.anyimage_settings.cutout_generate_normal else Cutout
            buttons = (
                *flat_and_solid_buttons(basic),
                ("DEPTH_SYMMETRY", "META_BALL", CutoutAI),
                ("DEPTH_SOLID", "SURFACE_NCURVE", CutoutAI),
            )
        open_shape_pie(
            context,
            event,
            source_object,
            selection_path,
            gesture=gesture,
            buttons=buttons,
            model=model,
        )
