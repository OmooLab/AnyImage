"""Rectify interaction and Blender image replacement."""

import math

import bpy
import numpy as np

from ..common.image_target import explicit_image_owner, prepare_image_undo, push_edit_undo
from ..common.image_preview import (
    draw_preview_caption,
    preview_draw_bounds,
    create_preview_texture,
    draw_preview_texture,
)
from ..common.tool_status import set_tool_status
from ..common.viewport import (
    draw_selection_polygon,
    mouse_position,
    tool_cancelled,
    draw_polygon_outline,
    drawing_in_region,
    finish_tool_overlay,
    start_tool_overlay,
    image_edit_poll,
    report_image_edit_exception,
    clicked_image_source,
    screen_path_to_image_pixels,
)
from ..common.selection import ImageEditWarning, selection_path_bounds, visible_pixel_bounds
from ..common.image_gesture import gesture_source
from ..common.animation import current_frame
from ..common.image import (
    image_size,
    create_linear_image_edit_result, image_content_signature, image_empty_bounds,
    image_rgba, is_image_empty, replace_image, require_image_empty,
)
from ..common.color_space import image_rgba_to_linear
from ..common.polygon import clip_polygon_halfplanes
from ..common.projective_image import (
    premultiplied_rgba, projective_output_size, quad_edge_dimensions, warp_projective_pixels,
)


MIN_INTERACTIVE_ASPECT = 0.05
MAX_INTERACTIVE_ASPECT = 20.0


def polygon_area(points):
    x, y = points.T
    return 0.5 * abs(float(x @ np.roll(y, -1) - y @ np.roll(x, -1)))


def validate_perspective_quad(points, min_area=1e-6):
    """Return four convex corners without changing their correspondence."""
    quad = np.asarray(points, dtype=np.float64)
    if quad.shape != (4, 2) or not np.isfinite(quad).all():
        raise ValueError("Rectify requires four valid image corners")
    edges = np.roll(quad, -1, axis=0) - quad
    if np.any(np.linalg.norm(edges, axis=1) < 2.0):
        raise ValueError("Rectify corners are too close together")
    crosses = np.cross(edges, np.roll(edges, -1, axis=0))
    if np.any(np.abs(crosses) <= 1e-8) or not (
        np.all(crosses > 0.0) or np.all(crosses < 0.0)
    ):
        raise ValueError("Rectify corners must define one convex quadrilateral")
    area = polygon_area(quad)
    if area < min_area:
        raise ValueError("Draw a larger Rectify quad")
    return quad


def corners_in_cyclic_order(points):
    """Order corners around their center, keeping incomplete lines in click order."""
    points = np.asarray(points, dtype=np.float64)
    if len(points) < 3:
        return points
    offset = points - points.mean(axis=0)
    return points[np.argsort(np.arctan2(offset[:, 1], offset[:, 0]))]


def validated_corner_ring(points, min_area=1e-6):
    """Return four distinct convex corners in cyclic order."""
    points = np.asarray(points, dtype=np.float64)
    if points.shape != (4, 2) or not np.isfinite(points).all():
        raise ValueError("Rectify requires four valid image corners")
    distances = np.linalg.norm(points[:, None] - points[None, :], axis=2)
    distances += np.eye(4) * 1e9
    if float(distances.min()) < 2.0:
        raise ValueError("Rectify corners are too close together")
    return validate_perspective_quad(corners_in_cyclic_order(points), min_area)


def canonical_perspective_quad(points):
    """Order four unordered points as source-oriented top-left through bottom-left."""
    ring = validated_corner_ring(points)
    candidates = []
    for winding in (ring, ring[::-1]):
        for start in range(4):
            candidate = np.roll(winding, -start, axis=0)
            top = candidate[1] - candidate[0]
            left = candidate[3] - candidate[0]
            score = top[0] / np.linalg.norm(top) + left[1] / np.linalg.norm(left)
            candidates.append((float(score), -candidate[0, 1], -candidate[0, 0], candidate))
    return max(candidates, key=lambda item: item[:3])[3]


def perspective_quad_overlaps_image(points, image_size):
    width, height = image_size
    if min(width, height) <= 0:
        raise ValueError("The source image has no readable dimensions")
    clipped = np.asarray(clip_polygon_halfplanes(
        points, ((1, 0, 0), (-1, 0, width), (0, 1, 0), (0, -1, height))
    ))
    if clipped.ndim != 2 or len(clipped) < 3:
        return False
    return polygon_area(clipped) > 1e-6


def perspective_quad_aspect(quad):
    """Estimate an initial output aspect from the visible quad edge lengths."""
    width, height = quad_edge_dimensions(quad)
    return min(
        max(float(width / max(height, 1e-8)), MIN_INTERACTIVE_ASPECT),
        MAX_INTERACTIVE_ASPECT,
    )


def perspective_placement_bounds(quad, output_size, trim_bounds):
    """Map a rectified Alpha trim back to an approximate source-image rectangle."""
    left, top, right, bottom = selection_path_bounds(quad)
    x0, y0, x1, y1 = trim_bounds
    width, height = output_size
    return (
        left + x0 * (right - left) / width, top + y0 * (bottom - top) / height,
        left + x1 * (right - left) / width, top + y1 * (bottom - top) / height,
    )


def extract_perspective_pixels(premultiplied, quad, aspect_ratio):
    output_size = projective_output_size(quad, aspect_ratio)
    rgba = warp_projective_pixels(premultiplied, quad, output_size)
    bounds = visible_pixel_bounds(rgba[..., 3] > 0.0)
    if bounds is None:
        raise ImageEditWarning("The edit contains no visible image pixels")
    left, top, right, bottom = bounds
    return rgba[top:bottom, left:right], perspective_placement_bounds(quad, output_size, bounds)


MIN_QUAD_AREA = 16.0
PREVIEW_TEXTURE_SIZE = 512
ASPECT_PIXELS_PER_DOUBLE = 240.0
ASPECT_PRESETS = (
    ("9 : 16", 9.0 / 16.0),
    ("3 : 4", 3.0 / 4.0),
    ("1 : 1", 1.0),
    ("4 : 3", 4.0 / 3.0),
    ("16 : 9", 16.0 / 9.0),
)


def interactive_preview_polygon(points, cursor):
    """Return the clicked points plus one distinct moving cursor point."""
    vertices = list(points)
    if (
        cursor is not None
        and vertices
        and len(vertices) < 4
        and math.dist(vertices[-1], cursor) >= 2.0
    ):
        vertices.append(cursor)
    return corners_in_cyclic_order(vertices)


def aspect_ratio_from_mouse(initial_ratio, horizontal_delta):
    ratio = initial_ratio * math.pow(
        2.0, float(horizontal_delta) / ASPECT_PIXELS_PER_DOUBLE
    )
    return min(max(ratio, MIN_INTERACTIVE_ASPECT), MAX_INTERACTIVE_ASPECT)


def snapped_aspect_ratio(aspect_ratio):
    label, ratio = min(
        ASPECT_PRESETS,
        key=lambda preset: abs(math.log(aspect_ratio / preset[1])),
    )
    return ratio, label


def aspect_ratio_label(aspect_ratio, preset_label=None):
    if preset_label is not None:
        return preset_label
    if aspect_ratio >= 1.0:
        return f"{aspect_ratio:.2f} : 1"
    return f"1 : {1.0 / aspect_ratio:.2f}"


def read_rectify_source(operator):
    """Read and check the source of an interactive perspective preview."""
    source = gesture_source(operator)
    with current_frame(source, operator.scene_frame) as frame:
        pixels = image_rgba(frame)
    if image_content_signature(source.data, pixels) != operator._source_signature:
        raise RuntimeError("The conversion source image has changed")
    return source, pixels


def _rectify_sampling_pixels(image, rgba):
    return premultiplied_rgba(image_rgba_to_linear(image, rgba))


def _apply_rectify(source, quad, aspect_ratio, scene_frame, sampling_pixels=None, *, prepare_undo=False):
    if sampling_pixels is None:
        validate_perspective_quad(quad)
        if not perspective_quad_overlaps_image(quad, image_size(source.data)):
            raise ImageEditWarning("Rectify quad does not overlap the source image")
        with current_frame(source, scene_frame) as frame:
            sampling_pixels = _rectify_sampling_pixels(frame, image_rgba(frame))
    rgba, placement_bounds = extract_perspective_pixels(sampling_pixels, quad, aspect_ratio)
    if prepare_undo:
        prepare_image_undo(source.data)
    result_image = create_linear_image_edit_result(source.data, rgba)
    replace_image(source, result_image, placement_bounds=placement_bounds)


def rectify(source, points, *, aspect_ratio=None):
    """Rectify the current frame of an Image Empty and return the Empty.

    Supply four corners in pixels from the top left, in any order. The
    width-to-height ratio defaults to the tool's estimate from the quad.
    """
    if not is_image_empty(source):
        raise ValueError("Rectify requires an Image Empty")
    scene = bpy.context.scene
    scene_frame = scene.frame_current
    explicit_image_owner(source, scene)
    quad = canonical_perspective_quad(points)
    if aspect_ratio is None:
        aspect_ratio = perspective_quad_aspect(quad)
    if not MIN_INTERACTIVE_ASPECT <= aspect_ratio <= MAX_INTERACTIVE_ASPECT:
        raise ValueError("Rectify aspect ratio must be between 0.05 and 20")
    _apply_rectify(source, quad, aspect_ratio, scene_frame, prepare_undo=True)
    push_edit_undo(Rectify.bl_label)
    return source


class Rectify(bpy.types.Operator):
    bl_idname = "anyimage.rectify"
    bl_label = "Rectify Image Perspective"
    bl_description = "Select four corners of an image area to correct its perspective into a rectangle."
    bl_options = {"REGISTER", "UNDO"}

    source_object_name: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    scene_frame: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})
    corners: bpy.props.FloatVectorProperty(size=8, options={"HIDDEN", "SKIP_SAVE"})
    aspect_ratio: bpy.props.FloatProperty(
        default=1.0,
        min=MIN_INTERACTIVE_ASPECT,
        max=MAX_INTERACTIVE_ASPECT,
        options={"HIDDEN", "SKIP_SAVE"},
    )

    _points = None
    _cursor = None
    _handle = None
    _timer = None
    _phase = "POINTS"
    _preview_texture = None
    _source_premultiplied = None
    _source_object = None
    _source_image = None
    _source_signature = None
    _initial_aspect_ratio = 1.0
    _aspect_preset_label = None
    _aspect_anchor_x = 0.0
    _area_pointer = 0
    _region_pointer = 0

    @classmethod
    def poll(cls, context):
        return image_edit_poll(context)

    def _draw_preview(self):
        if self._preview_texture is None:
            return
        region = bpy.context.region
        bounds = preview_draw_bounds(
            (region.width, region.height), self.aspect_ratio,
        )
        draw_preview_texture(self._preview_texture, bounds)
        left, bottom, width, height = bounds
        right, top = left + width, bottom + height
        draw_polygon_outline(
            ((left, bottom), (right, bottom), (right, top), (left, top)),
            (0.8, 0.8, 0.8, 0.85),
        )
        draw_preview_caption(region, aspect_ratio_label(self.aspect_ratio, self._aspect_preset_label))

    def _draw_overlay(self):
        if self._phase == "ASPECT":
            self._draw_preview()
        elif self._points:
            draw_selection_polygon(interactive_preview_polygon(self._points, self._cursor))

    def _set_point_status(self, context):
        label = bpy.app.translations.pgettext_iface("Place Corner {index}/4")
        set_tool_status(
            context,
            (label.format(index=len(self._points) + 1), "LEFTMOUSE"),
            ("Remove Point", "RIGHTMOUSE"),
            cancel_event="ESC",
        )

    def _set_aspect_status(self, context):
        set_tool_status(
            context,
            ("Snap to Preset", "LEFT_CTRL"),
            ("Confirm", "LEFTMOUSE"),
        )

    def _update_aspect(self, context, event):
        ratio = aspect_ratio_from_mouse(
            self._initial_aspect_ratio,
            float(event.mouse_x) - self._aspect_anchor_x,
        )
        if event.ctrl:
            self.aspect_ratio, self._aspect_preset_label = snapped_aspect_ratio(ratio)
        else:
            self.aspect_ratio = ratio
            self._aspect_preset_label = None
        context.area.tag_redraw()

    def _finish(self, context):
        finish_tool_overlay(self, context)
        if self._timer is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        self._preview_texture = None
        self._source_premultiplied = None

    def cancel(self, context):
        self._finish(context)

    def invoke(self, context, event):
        source_object = clicked_image_source(context, event)
        if source_object is None:
            return {"PASS_THROUGH"}
        self.scene_frame = context.scene.frame_current
        try:
            with current_frame(source_object, self.scene_frame) as frame:
                self._source_signature = image_content_signature(source_object.data, image_rgba(frame))
        except ValueError as error:
            self.report({"WARNING"}, str(error))
            return {"CANCELLED"}
        self.source_object_name = source_object.name
        self._source_object = source_object
        self._source_image = source_object.data
        self._source_matrix = source_object.matrix_world.copy()
        self._phase = "POINTS"
        self._preview_texture = None
        self._source_premultiplied = None
        self._points = [mouse_position(event)]
        self._cursor = self._points[0]
        self._timer = context.window_manager.event_timer_add(0.1, window=context.window)
        self._set_point_status(context)
        return start_tool_overlay(self, context)

    def modal(self, context, event):
        if tool_cancelled(context, event, Rectify.bl_idname):
            self._finish(context)
            return {"CANCELLED"}
        if self._phase == "ASPECT":
            return self._modal_aspect(context, event)
        return self._modal_points(context, event)

    def _modal_points(self, context, event):
        if event.type == "RIGHTMOUSE" and event.value == "PRESS":
            if len(self._points) == 1:
                self._finish(context)
                return {"CANCELLED"}
            self._points.pop()
            self._cursor = self._points[-1]
            self._set_point_status(context)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if not drawing_in_region(self._area_pointer, self._region_pointer):
            return {"PASS_THROUGH"}
        if event.type == "MOUSEMOVE":
            self._cursor = mouse_position(event)
            context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            point = mouse_position(event)
            if math.dist(point, self._points[-1]) < 2.0:
                return {"RUNNING_MODAL"}
            self._points.append(point)
            if len(self._points) < 4:
                self._set_point_status(context)
                context.area.tag_redraw()
                return {"RUNNING_MODAL"}
            try:
                self._begin_aspect_preview(context, event)
            except (RuntimeError, TypeError, ValueError) as error:
                report_image_edit_exception(self, error)
                self._finish(context)
                return {"CANCELLED"}
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}

    def _modal_aspect(self, context, event):
        if event.type == "MOUSEMOVE" or (
            event.type in {"LEFT_CTRL", "RIGHT_CTRL"} and event.value in {"PRESS", "RELEASE"}
        ):
            self._update_aspect(context, event)
            return {"RUNNING_MODAL"}
        if event.type == "RIGHTMOUSE" and event.value == "PRESS":
            self._finish(context)
            return {"CANCELLED"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            if not drawing_in_region(self._area_pointer, self._region_pointer):
                return {"PASS_THROUGH"}
            try:
                return self.execute(context)
            finally:
                self._finish(context)
        return {"PASS_THROUGH"}

    def _begin_aspect_preview(self, context, event):
        validated_corner_ring(self._points, MIN_QUAD_AREA)
        source, pixels = read_rectify_source(self)
        image = source.data
        size = image_size(image)
        quad = screen_path_to_image_pixels(
            self._points, context.region, context.region_data, self._source_matrix,
            image_empty_bounds(source, size), size,
        )
        quad = canonical_perspective_quad(quad)
        if not perspective_quad_overlaps_image(quad, size):
            raise ImageEditWarning("Rectify quad does not overlap the source image")

        self._source_premultiplied = _rectify_sampling_pixels(image, pixels)
        del pixels
        preview_size = (PREVIEW_TEXTURE_SIZE, PREVIEW_TEXTURE_SIZE)
        preview = warp_projective_pixels(self._source_premultiplied, quad, preview_size)
        self._preview_texture = create_preview_texture(preview)

        self.corners = quad.ravel()
        self.aspect_ratio = perspective_quad_aspect(quad)
        self._initial_aspect_ratio = self.aspect_ratio
        self._aspect_preset_label = None
        center_x = event.mouse_x - event.mouse_region_x + context.region.width * 0.5
        center_y = event.mouse_y - event.mouse_region_y + context.region.height * 0.5
        context.window.cursor_warp(round(center_x), round(center_y))
        self._aspect_anchor_x = center_x
        self._phase = "ASPECT"
        self._cursor = None
        self._set_aspect_status(context)
        context.area.tag_redraw()

    def execute(self, context):
        try:
            if self._source_object is not None:
                source_object = read_rectify_source(self)[0]
            else:
                source_object = require_image_empty(self.source_object_name)
                if not self.properties.is_property_set("scene_frame"):
                    self.scene_frame = context.scene.frame_current
            self.source_object_name = source_object.name
            quad = np.asarray(self.corners).reshape(4, 2)
            _apply_rectify(source_object, quad, self.aspect_ratio, self.scene_frame, self._source_premultiplied)
        except (OverflowError, RuntimeError, TypeError, ValueError) as error:
            report_image_edit_exception(self, error)
            return {"CANCELLED"}
        finally:
            self._source_premultiplied = None
            self._source_object = None
            self._source_image = None
            self._source_signature = None
        return {"FINISHED"}
