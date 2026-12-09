"""Frame interaction, source preparation, and Blender image replacement."""

import bpy

from ...common.animation import current_frame
from ...common.image import (
    create_linear_image_edit_result,
    image_empty_bounds,
    image_rgba,
    is_animated_image,
    is_image_empty,
    replace_image,
)
from ...common.projective_image import premultiplied_rgba
from ...common.color_space import image_rgba_to_linear
from ...preferences import configured_max_frame_resolution
from ...common.tool_status import set_tool_status
from ...common.viewport import (
    active_image_edit_source,
    draw_selection_polygon,
    mouse_position,
    tool_cancelled,
    finish_tool_overlay,
    start_tool_overlay,
    image_edit_poll,
    rectangle_screen_path,
    report_image_edit_exception,
)
from ...common.selection import ImageEditWarning
from .projection import (
    frame_depth_location,
    frame_output_size,
    frame_result_transform,
    frame_source_overlap,
    frame_source_projection,
)
from .compositing import composite_frame_pixels


FRAME_TOOL_ID = "anyimage.frame"


def _project_frame_object(source_object, view3d, region_size):
    return frame_source_projection(
        view3d.perspective_matrix,
        view3d.view_matrix,
        source_object.matrix_world,
        image_empty_bounds(source_object),
        region_size,
        perspective=view3d.is_perspective,
    )


def selected_frame_sources(context):
    """Return selected Image Empties with the active object last."""
    active = active_image_edit_source(context)
    sources = [
        source for source in context.selected_objects if is_image_empty(source)
    ]
    sources.remove(active)
    sources.append(active)
    return tuple(sources)


def apply_frame(context, source_objects, frame_quad):
    """Bake selected projections into the active Image Empty."""
    active = context.active_object
    if active not in source_objects:
        raise ValueError("The active Image Empty is not a Frame source")
    view3d = context.region_data
    region_size = (context.region.width, context.region.height)
    active_source = _project_frame_object(active, view3d, region_size)
    active_overlap = frame_source_overlap(active_source, frame_quad)
    if not active_overlap:
        raise ImageEditWarning("Frame does not overlap the active Image Empty")
    output_size = frame_output_size(
        frame_quad,
        region_size,
        configured_max_frame_resolution(context),
    )
    sources = []
    buffers = {}
    for obj in source_objects:
        is_active = obj == active
        source = active_source if is_active else _project_frame_object(obj, view3d, region_size)
        key = obj if is_animated_image(obj.data) else obj.data
        if key not in buffers:
            with current_frame(obj) as image:
                rgba = image_rgba_to_linear(image, image_rgba(image))
            buffers[key] = {"rgba": rgba}
            if len(source_objects) > 1:
                buffers[key]["pixels"] = premultiplied_rgba(rgba)
        source.update(buffers[key], active=is_active, name=obj.name)
        sources.append(source)
    rgba = composite_frame_pixels(sources, frame_quad, output_size)
    depth_location = frame_depth_location(active_source, active_overlap, active.matrix_world.translation)
    matrix, display_size = frame_result_transform(
        frame_quad,
        depth_location,
        context.region,
        view3d,
        output_size,
    )
    result_image = create_linear_image_edit_result(active.data, rgba)
    old_matrix = active.matrix_world.copy()
    old_display_size = active.empty_display_size
    old_offset = tuple(active.empty_image_offset)
    try:
        active.matrix_world = matrix
        active.empty_display_size = display_size
        active.empty_image_offset = (-0.5, -0.5)
        replace_image(
            active, result_image,
            removed_objects=tuple(source for source in source_objects if source != active),
        )
    except Exception:
        active.matrix_world = old_matrix
        active.empty_display_size = old_display_size
        active.empty_image_offset = old_offset
        raise
    for source in source_objects:
        if source != active:
            bpy.data.objects.remove(source, do_unlink=True)
    return active


class FrameImages(bpy.types.Operator):
    bl_idname = "anyimage.frame_images"
    bl_label = "Frame Images"
    bl_description = "Draw a rectangle to combine selected images into one image from the current view."
    bl_options = {"UNDO"}

    _sources = ()
    _start = None
    _cursor = None
    _handle = None

    @classmethod
    def poll(cls, context):
        return image_edit_poll(context)

    def _draw_overlay(self):
        frame = rectangle_screen_path(self._start, self._cursor)
        if frame:
            draw_selection_polygon(frame)

    def _finish(self, context):
        self._sources = ()
        finish_tool_overlay(self, context)

    def cancel(self, context):
        self._finish(context)

    def invoke(self, context, event):
        try:
            self._sources = selected_frame_sources(context)
        except (TypeError, ValueError) as error:
            report_image_edit_exception(self, error)
            return {"CANCELLED"}
        self._start = self._cursor = mouse_position(event)
        set_tool_status(context, ("Draw Frame", "DRAG"))
        return start_tool_overlay(self, context)

    def modal(self, context, event):
        if tool_cancelled(context, event, FRAME_TOOL_ID) or (event.type == "RIGHTMOUSE" and event.value == "PRESS"):
            self._finish(context)
            return {"CANCELLED"}
        if event.type == "MOUSEMOVE":
            self._cursor = mouse_position(event)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if event.type != "LEFTMOUSE" or event.value != "RELEASE":
            return {"PASS_THROUGH"}
        try:
            self._cursor = mouse_position(event)
            frame = rectangle_screen_path(self._start, self._cursor)
            if not frame:
                return {"CANCELLED"}
            current = selected_frame_sources(context)
            if current[-1] != self._sources[-1] or set(current) != set(self._sources):
                raise ValueError("The selected Image Empties changed during Frame")
            apply_frame(context, self._sources, frame)
            return {"FINISHED"}
        except ReferenceError:
            self.report({"ERROR"}, "The selected Image Empties changed during Frame")
        except (RuntimeError, TypeError, ValueError) as error:
            report_image_edit_exception(self, error)
        finally:
            self._finish(context)
        return {"CANCELLED"}
