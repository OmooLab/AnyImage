"""Shared Cutout and Mask gestures and their viewport previews."""

import math
import time

from . import polygon as polygon_geometry
from .image import image_empty_bounds, image_size, is_image_empty
from .selection import ImageEditWarning, SelectionPath
from .tool_status import set_tool_status
from .viewport import (
    active_image_edit_source,
    clicked_image_source,
    draw_overlay_geometry,
    draw_polygon_outline,
    mouse_position,
    tool_cancelled,
    finish_tool_overlay,
    start_tool_overlay,
    image_edit_poll,
    report_image_edit_exception,
    screen_path_to_image_pixels,
)

LASSO_POINT_DISTANCE = 2.0
LASSO_SIMPLIFY_TOLERANCE = 0.75
POLYLINE_CLOSE_RADIUS = 15.0
POLYLINE_CLOSE_MIN_RADIUS = 1.0
POLYLINE_DOUBLE_CLICK_DISTANCE = 5.0
POLYLINE_DOUBLE_CLICK_INTERVAL = 0.35


def polyline_close_indicator_radius(distance, ui_scale):
    """Return Blender's progressive Polyline start-circle radius."""
    radius = POLYLINE_CLOSE_RADIUS * ui_scale
    if distance >= radius * radius:
        return None
    factor = distance / (radius * radius)
    smooth = factor * factor * (3.0 - 2.0 * factor)
    return radius + (POLYLINE_CLOSE_MIN_RADIUS * ui_scale - radius) * smooth


def append_lasso_point(path, point, samples):
    """Append a sample with bounded error over the complete active segment."""
    point = (float(point[0]), float(point[1]))
    if not path:
        path.append(point)
        samples[:] = [point]
        return True
    if point == path[-1]:
        return False
    previous = path[-1]
    if len(path) >= 2 and 1 < len(samples) < 128:
        anchor = path[-2]
        dx, dy = point[0] - anchor[0], point[1] - anchor[1]
        squared = dx * dx + dy * dy
        if squared > 0:
            def within_segment(sample):
                x, y = sample[0] - anchor[0], sample[1] - anchor[1]
                factor = (x * dx + y * dy) / squared
                return (0 <= factor <= 1 and
                        abs(x * dy - y * dx) <= LASSO_SIMPLIFY_TOLERANCE * math.sqrt(squared))
            if all(within_segment(sample) for sample in samples):
                path[-1] = point
                samples.append(point)
                return True
    path.append(point)
    samples[:] = [previous, point]
    return True


def draw_polyline_close_indicator(center, radius, ui_scale=1.0):
    draw_polygon_outline(polygon_geometry.circle_vertices(center, radius), (1.0, 1.0, 1.0, 0.8))
    draw_polygon_outline(
        polygon_geometry.circle_vertices(center, radius + float(ui_scale)),
        (0.4, 0.4, 0.4, 0.8),
    )


def gesture_source(operator):
    """Resolve the original gesture binding, including after an object rename."""
    source = operator._source_object
    try:
        if is_image_empty(source) and source.data == operator._source_image:
            return source
    except ReferenceError:
        pass
    raise ImageEditWarning("The source image target is no longer available or has changed")


class ImageGesture:
    active_tool_id = None
    confirm_on_release = False
    _polyline_confirm_type = None
    _path = None
    _cursor = None
    _handle = None
    _preview_polygon = None
    _fill_triangles = ()
    _outline_segments = ()
    _path_samples = None
    _ui_scale = 1.0

    @classmethod
    def poll(cls, context):
        return image_edit_poll(context)

    def _draw_overlay(self):
        if not self._path:
            return
        color = ((1.0, 0.25, 0.2, 0.16) if getattr(self, "mode", "SET") == "SUBTRACT"
                 else (1.0, 1.0, 1.0, 0.16))
        self._draw_preview(color)

    def _draw_preview(self, color):
        polygon = tuple(self._path)
        if self.gesture == "POLYLINE" and self._cursor is not None and self._cursor != polygon[-1]:
            polygon += (self._cursor,)
        if polygon != self._preview_polygon:
            self._preview_polygon = polygon
            self._fill_triangles, self._outline_segments = polygon_geometry.preview_fill_geometry(polygon)
        if self._fill_triangles:
            self._draw_selection_fill(color)
        if self._outline_segments:
            draw_overlay_geometry("LINES", self._outline_segments, (1.0, 1.0, 1.0, 0.9))
        if self.gesture == "POLYLINE" and len(self._path) >= 3 and self._cursor is not None:
            radius = polyline_close_indicator_radius(math.dist(self._cursor, self._path[0]), self._ui_scale)
            if radius is not None:
                draw_polyline_close_indicator(self._path[0], radius, self._ui_scale)

    def _draw_selection_fill(self, color):
        draw_overlay_geometry("TRIS", self._fill_triangles, color)

    def _set_gesture_status(self, context):
        if self.gesture == "POLYLINE":
            set_tool_status(
                context,
                ("Add Point", "LEFTMOUSE"),
                (self.finish_label, "RET"),
                ("Remove Point", "RIGHTMOUSE"),
                cancel_event="ESC",
            )
        else:
            set_tool_status(context, (self.finish_label, "DRAG"))

    def _finish(self, context):
        finish_tool_overlay(self, context)
        self._source_object = self._source_image = self._source_matrix = None
        self._path = self._path_samples = self._cursor = self._preview_polygon = None
        self._fill_triangles = self._outline_segments = ()

    def cancel(self, context):
        self._finish(context)

    def invoke(self, context, event):
        self._read_gesture_settings(context)
        start_event = "PRESS" if self.gesture == "POLYLINE" else "CLICK_DRAG"
        if event.value != start_event:
            return {"PASS_THROUGH"}
        if start_event == "CLICK_DRAG":
            try:
                source_object = active_image_edit_source(context)
            except ImageEditWarning as error:
                self.report({"WARNING"}, str(error))
                return {"CANCELLED"}
            point = (event.mouse_prev_press_x - context.region.x,
                     event.mouse_prev_press_y - context.region.y)
        else:
            source_object = clicked_image_source(context, event)
            if source_object is None:
                return {"PASS_THROUGH"}
            point = mouse_position(event)
        self._source_object = source_object
        self._source_image = source_object.data
        self._source_matrix = source_object.matrix_world.copy()
        self._path = [point]
        self._cursor = point
        self._preview_polygon = None
        self._fill_triangles = ()
        self._outline_segments = ()
        self._path_samples = [point]
        if self.gesture == "POLYLINE":
            preferences = getattr(context, "preferences", None)
            system = getattr(preferences, "system", None)
            self._ui_scale = float(getattr(system, "ui_scale", 1.0) or 1.0)
            inputs = getattr(preferences, "inputs", None)
            interval_ms = getattr(inputs, "double_click_time", None)
            self._double_click_interval = interval_ms / 1000 if interval_ms else POLYLINE_DOUBLE_CLICK_INTERVAL
            self._last_click = (point, time.monotonic())
            self._polyline_confirm_type = None
        self._set_gesture_status(context)
        return start_tool_overlay(self, context)

    def _complete(self, context, event):
        source = gesture_source(self)
        if len(self._path) < 3:
            self._finish(context)
            return {"CANCELLED"}
        pixels = screen_path_to_image_pixels(
            self._path, context.region, context.region_data, self._source_matrix,
            image_empty_bounds(source), image_size(source.data),
        )
        selection = SelectionPath(points=pixels)
        self._finish(context)
        return self._submit_selection_path(context, event, source, selection)

    def _confirm_polyline(self, context, event):
        if len(self._path) < 3:
            return {"RUNNING_MODAL"}
        if self.confirm_on_release:
            # The shape pie must open on release so it cannot consume the initiating press.
            self._polyline_confirm_type = event.type
            return {"RUNNING_MODAL"}
        return self._complete(context, event)

    def _modal_polyline(self, context, event):
        if self._polyline_confirm_type is not None:
            if event.type == self._polyline_confirm_type and event.value == "RELEASE":
                self._polyline_confirm_type = None
                return self._complete(context, event)
            return {"RUNNING_MODAL"}
        if event.type == "RIGHTMOUSE" and event.value == "PRESS":
            if len(self._path) == 1:
                self._finish(context)
                return {"CANCELLED"}
            self._path.pop()
            self._cursor = self._path[-1]
            self._last_click = None
        elif (event.type in {"RET", "NUMPAD_ENTER"} and event.value == "PRESS") or (
            event.type == "LEFTMOUSE" and event.value == "DOUBLE_CLICK"
        ):
            return self._confirm_polyline(context, event)
        elif event.type == "MOUSEMOVE":
            self._cursor = mouse_position(event)
        elif event.type == "LEFTMOUSE" and event.value == "PRESS":
            point = mouse_position(event)
            now = time.monotonic()
            if len(self._path) >= 3:
                if math.dist(point, self._path[0]) <= POLYLINE_CLOSE_RADIUS * self._ui_scale:
                    return self._confirm_polyline(context, event)
                if self._last_click is not None:
                    previous, timestamp = self._last_click
                    if (0 <= now - timestamp <= self._double_click_interval
                            and math.dist(point, previous) <= POLYLINE_DOUBLE_CLICK_DISTANCE * self._ui_scale):
                        return self._confirm_polyline(context, event)
            if math.dist(point, self._path[-1]) >= LASSO_POINT_DISTANCE:
                self._path.append(point)
            self._last_click = (point, now)
            self._cursor = point
        else:
            return {"PASS_THROUGH"}
        context.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if tool_cancelled(context, event, self.active_tool_id):
            self._finish(context)
            return {"CANCELLED"}
        try:
            if self.gesture == "POLYLINE":
                return self._modal_polyline(context, event)
            if event.type == "RIGHTMOUSE" and event.value == "PRESS":
                self._finish(context)
                return {"CANCELLED"}
            released = event.type == "LEFTMOUSE" and event.value == "RELEASE"
            if event.type != "MOUSEMOVE" and not released:
                return {"PASS_THROUGH"}
            self._cursor = mouse_position(event)
            changed = append_lasso_point(self._path, self._cursor, self._path_samples)
            if released:
                return self._complete(context, event)
            if changed:
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        except (RuntimeError, TypeError, ValueError) as error:
            report_image_edit_exception(self, error)
            self._finish(context)
            return {"CANCELLED"}
