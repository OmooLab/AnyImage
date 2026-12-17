from math import isfinite

import bpy

from ...runtime import runtime
from ...preferences import configured_cutout_boundary_padding
from ...properties import (
    MIN_CUTOUT_EDGE_LENGTH,
    cutout_alpha_threshold_property,
    cutout_fine_outline_property,
    cutout_edge_length_property,
    cutout_gesture_property,
)
from ...common.animation import current_frame
from ...common.image import image_rgba, is_image_empty, require_image_empty
from ...common.selection import ImageEditWarning, SelectionPath
from ...common.image_gesture import ImageGesture
from ...common.viewport import report_image_edit_exception
from .geometry import cutout_selection_mask
from .object import CutoutSource, create_cutout_shape
from .shape import CUTOUT_NODE_GROUP_NAMES, CUTOUT_SHAPE_LABELS, DEPTH_CUTOUT_SHAPES
from .preview import CutoutGridPreview, screen_to_grid_matrix

_HIDDEN = {"HIDDEN", "SKIP_SAVE"}


def cutout_mode(gesture):
    return "SHELL" if gesture == "POLYLINE" else "BALLOON"


def read_image_selection(source, path, alpha_threshold):
    """Read one frame and apply the selection path and opacity threshold."""
    with current_frame(source) as frame:
        rgba = image_rgba(frame)
    selection = cutout_selection_mask(rgba, path, alpha_threshold=alpha_threshold)
    return source, rgba, selection


def read_cutout_selection(operator, shapes):
    source = require_image_empty(operator.source_object_name)
    if operator.shape not in shapes:
        raise ValueError(f"Unsupported Cutout shape: {operator.shape}")
    path = SelectionPath.from_json(operator.selection_path_json)
    return read_image_selection(source, path, operator.alpha_threshold)


def create_local_cutout(context, source, rgba, selection, *, shape, mode, edge_length,
                        alpha_threshold, fine_outline, report=None):
    return create_cutout_shape(
        context, CutoutSource.capture(context, source, selection.bounds, rgba),
        shape, edge_length, selection, alpha_threshold=alpha_threshold, fine_outline=fine_outline,
        boundary_padding=configured_cutout_boundary_padding(context), mode=mode, report=report,
    )


def cutout(source, points=None, *, shape="FLAT", mode="BALLOON", edge_length=None,
           alpha_threshold=None, fine_outline=None, generate_normal=None, on_done=None):
    """Return a Job whose result is the new mesh object.

    By default, use the full current frame of an Image Empty and its alpha.
    To limit the area, pass at least three (x, y) pixel coordinates measured
    from the top left. The polygon closes automatically.
    Shapes are FLAT (default), SOLID, DEPTH_SOLID and DEPTH_SYMMETRY. Mode is
    BALLOON or SHELL. Omitted tool settings come from the current scene. Depth shapes
    always generate normals. Lite supports FLAT and SOLID without normals.
    Use on_done(job) in interactive Blender, or job.wait() in background mode.
    """
    steps = _cutout_job(
        source, points, shape=shape, mode=mode, edge_length=edge_length,
        alpha_threshold=alpha_threshold, fine_outline=fine_outline, generate_normal=generate_normal,
    )
    return runtime.submit(steps, on_done=on_done)


def _cutout_job(source, points, *, shape, mode, edge_length, alpha_threshold, fine_outline, generate_normal):
    context = bpy.context
    settings = context.scene.anyimage_settings
    if edge_length is None:
        edge_length = settings.cutout_edge_length
    if alpha_threshold is None:
        alpha_threshold = settings.cutout_alpha_threshold
    if fine_outline is None:
        fine_outline = settings.cutout_fine_outline

    if not is_image_empty(source):
        raise ValueError("Cutout requires an Image Empty")
    if shape not in CUTOUT_NODE_GROUP_NAMES:
        raise ValueError(f"Unsupported Cutout shape: {shape}")
    if mode not in {"BALLOON", "SHELL"}:
        raise ValueError(f"Unsupported Cutout mode: {mode}")
    if not isfinite(edge_length) or edge_length < MIN_CUTOUT_EDGE_LENGTH:
        raise ValueError(f"Edge length must be at least {MIN_CUTOUT_EDGE_LENGTH}")
    if not 0 <= alpha_threshold <= 1:
        raise ValueError("Alpha threshold must be between 0 and 1")
    if not isinstance(fine_outline, bool) or (generate_normal is not None and not isinstance(generate_normal, bool)):
        raise TypeError("fine_outline and generate_normal must be booleans")

    path = None if points is None else SelectionPath(points)
    context.view_layer.update()
    inputs = read_image_selection(source, path, alpha_threshold)
    options = dict(shape=shape, mode=mode, edge_length=edge_length,
                   alpha_threshold=alpha_threshold, fine_outline=fine_outline)
    if shape not in DEPTH_CUTOUT_SHAPES:
        normal = generate_normal
        if normal is None and getattr(settings, "cutout_generate_normal", False):
            from ...common.ai import ai_ready

            normal = ai_ready()
        if not normal:
            return create_local_cutout(context, *inputs, **options)
    if runtime.server is None:
        raise ValueError("Depth and normal maps require the full edition of Any Image")

    from .ai_operators import create_ai_cutout

    task = create_ai_cutout(context, *inputs, **options)
    del inputs
    return (yield from task)


class CreateCutoutShape(bpy.types.Operator):
    bl_idname = "anyimage.create_cutout_shape"
    bl_label = "Cutout Selection to Shape"
    bl_options = {"INTERNAL"}

    source_object_name: bpy.props.StringProperty(options=_HIDDEN)
    selection_path_json: bpy.props.StringProperty(options=_HIDDEN)
    shape: bpy.props.StringProperty(default="SOLID", options=_HIDDEN)
    gesture: bpy.props.StringProperty(default="LASSO", options=_HIDDEN)
    edge_length: cutout_edge_length_property(options=_HIDDEN)
    alpha_threshold: cutout_alpha_threshold_property()
    fine_outline: cutout_fine_outline_property()

    def execute(self, context):
        try:
            source, rgba, selection = read_cutout_selection(self, {"FLAT", "SOLID"})
            context.view_layer.objects.active = source
            source.select_set(True)
            create_local_cutout(
                context, source, rgba, selection,
                shape=self.shape, mode=cutout_mode(self.gesture), edge_length=self.edge_length,
                alpha_threshold=self.alpha_threshold, fine_outline=self.fine_outline, report=self.report,
            )
        except (ImageEditWarning, OSError, RuntimeError, TypeError, ValueError) as error:
            report_image_edit_exception(self, error)
            return {"CANCELLED"}
        return {"FINISHED"}


def flat_and_solid_buttons(operator):
    return (("FLAT", "MESH_GRID", operator), ("SOLID", "MESH_UVSPHERE", operator))


def open_shape_pie(
    context,
    event,
    source_object,
    selection_path,
    *,
    gesture="LASSO",
    buttons=None,
):
    if buttons is None:
        buttons = flat_and_solid_buttons(CreateCutoutShape)
    settings = context.scene.anyimage_settings
    parameters = {
        "source_object_name": source_object.name,
        "selection_path_json": selection_path.to_json(),
        "edge_length": settings.cutout_edge_length,
        "alpha_threshold": settings.cutout_alpha_threshold,
        "fine_outline": settings.cutout_fine_outline,
        "gesture": gesture,
    }

    def draw(menu, _context):
        pie = menu.layout.menu_pie()
        for shape, icon, operator_type in buttons:
            operator = pie.operator(
                operator_type.bl_idname, text=CUTOUT_SHAPE_LABELS[shape], text_ctxt="AnyImage", icon=icon,
            )
            operator.shape = shape
            for name, value in parameters.items():
                setattr(operator, name, value)

    context.window_manager.popup_menu_pie(
        event,
        draw,
        title="Cutout Shape",
        icon="MESH_DATA",
    )


class SelectCutoutSelection(ImageGesture, bpy.types.Operator):
    bl_idname = "anyimage.select_cutout_selection"
    bl_label = "Start Cutout Selection"
    bl_description = (
        "Select an Image Empty area with a lasso or polyline, then choose its mesh shape"
    )
    bl_options = {"INTERNAL"}
    finish_label = "Choose Shape"
    active_tool_id = "anyimage.cutout_lasso"
    gesture: cutout_gesture_property()
    confirm_on_release = True
    show_shape_menu = staticmethod(open_shape_pie)

    _grid_preview = None

    def _draw_selection_fill(self, color):
        context = bpy.context
        try:
            transform = screen_to_grid_matrix(
                (context.region.width, context.region.height),
                context.region_data.perspective_matrix,
                self._source_matrix,
                context.scene.anyimage_settings.cutout_edge_length,
            )
        except ValueError:
            # An edge-on image plane has no invertible screen projection.
            return super()._draw_selection_fill(color)
        if self._grid_preview is None:
            self._grid_preview = CutoutGridPreview()
        self._grid_preview.draw(self._fill_triangles, color, transform)

    def _finish(self, context):
        self._grid_preview = None
        super()._finish(context)

    def _read_gesture_settings(self, context):
        self.gesture = context.scene.anyimage_settings.cutout_gesture

    def _submit_selection_path(self, context, event, source_object, selection_path):
        self.show_shape_menu(context, event, source_object, selection_path, gesture=self.gesture)
        return {"FINISHED"}
