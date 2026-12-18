from math import isfinite
from typing import Literal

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
from .shape import CUTOUT_SHAPE_LABELS
from .preview import CutoutGridPreview, screen_to_grid_matrix

_HIDDEN = {"HIDDEN", "SKIP_SAVE"}
_LOCAL_SHAPES = {"FLAT", "SOLID"}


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


def cutout(source, points=None, *, shape: Literal["FLAT", "SOLID"] = "FLAT",
           mode: Literal["BALLOON", "SHELL"] = "BALLOON", edge_length=None,
           alpha_threshold=None, fine_outline=None, on_done=None):
    """Return a Job that creates a FLAT or SOLID mesh from an Image Empty.

    Use the full current frame and its alpha, or pass at least three (x, y)
    pixel coordinates from the top left. Omitted tool settings use the scene.
    """
    def _cutout_job():
        yield from ()  # Local Cutout completes on the first step.
        inputs, options = prepare_cutout(
            source, points, _LOCAL_SHAPES, shape=shape, mode=mode, edge_length=edge_length,
            alpha_threshold=alpha_threshold, fine_outline=fine_outline,
        )
        return create_local_cutout(bpy.context, *inputs, **options)

    return runtime.submit(_cutout_job(), on_done=on_done)


def prepare_cutout(source, points, shapes, *, shape, mode, edge_length, alpha_threshold, fine_outline):
    """Resolve tool settings and read the current frame for either edition."""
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
    if shape not in shapes:
        raise ValueError(f"Unsupported Cutout shape: {shape}")
    if mode not in {"BALLOON", "SHELL"}:
        raise ValueError(f"Unsupported Cutout mode: {mode}")
    if not isfinite(edge_length) or edge_length < MIN_CUTOUT_EDGE_LENGTH:
        raise ValueError(f"Edge length must be at least {MIN_CUTOUT_EDGE_LENGTH}")
    if not 0 <= alpha_threshold <= 1:
        raise ValueError("Alpha threshold must be between 0 and 1")
    if not isinstance(fine_outline, bool):
        raise TypeError("fine_outline must be a boolean")

    path = None if points is None else SelectionPath(points)
    context.view_layer.update()
    inputs = read_image_selection(source, path, alpha_threshold)
    options = dict(shape=shape, mode=mode, edge_length=edge_length,
                   alpha_threshold=alpha_threshold, fine_outline=fine_outline)
    return inputs, options


class Cutout(bpy.types.Operator):
    bl_idname = "anyimage.cutout"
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
            source, rgba, selection = read_cutout_selection(self, _LOCAL_SHAPES)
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
    model=None,
):
    if buttons is None:
        buttons = flat_and_solid_buttons(Cutout)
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
            if operator_type is not Cutout:
                operator.model = model
            for name, value in parameters.items():
                setattr(operator, name, value)

    context.window_manager.popup_menu_pie(
        event,
        draw,
        title="Cutout Shape",
        icon="MESH_DATA",
    )


class CutoutGesture(ImageGesture, bpy.types.Operator):
    bl_idname = "anyimage.cutout_gesture"
    bl_label = "Start Cutout Selection"
    bl_description = (
        "Select an Image Empty area with a lasso or polyline, then choose its mesh shape"
    )
    bl_options = {"INTERNAL"}
    finish_label = "Choose Shape"
    active_tool_id = Cutout.bl_idname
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
