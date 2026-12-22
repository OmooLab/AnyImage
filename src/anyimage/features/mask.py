import bpy

from ..common import polygon as polygon_geometry
from ..common.animation import current_frame
from ..common.image import (
    image_size,
    create_image_edit_result,
    image_empty_bounds,
    image_rgba,
    is_image_empty,
)
from ..common.image_target import ImageEditTarget, push_edit_undo
from ..common.selection import (
    rasterize_selection_path,
    SelectionPath,
)
from ..common.image_gesture import ImageGesture, gesture_source
from ..common.viewport import report_image_edit_exception, screen_path_to_image_pixels
from ..properties import (
    mask_gesture_property,
    mask_mode_property,
    mask_radius_property,
)

def apply_alpha_mask(source_rgba, selection_mask, mode):
    """Edit alpha in the supplied top-down RGBA buffer."""
    import numpy as np

    rgba = np.asarray(source_rgba, dtype=np.float32)
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        raise ValueError("The source image must contain RGBA pixels")
    alpha = rgba[..., 3]
    region, values = selection_mask.region_in(alpha)
    if mode == "SET":
        selected = region * values
        alpha.fill(0)
        region[:] = selected
    elif mode == "EXTEND":
        np.maximum(region, values, out=region)
    elif mode == "SUBTRACT":
        region *= 1.0 - values
    else:
        raise ValueError(f"Unsupported Mask mode: {mode}")
    np.clip(alpha, 0.0, 1.0, out=alpha)
    return rgba


def rasterize_brush_path(image_size, path, radius, project_path):
    """Project the shared Brush footprint and antialias its complete union."""
    paths = (
        SelectionPath(points=project_path(polygon))
        for polygon in polygon_geometry.brush_footprint_polygons(path, radius)
    )
    return rasterize_selection_path(image_size, paths, antialias=True)


def _polygon_mask(source, path):
    return rasterize_selection_path(image_size(source.data), path, antialias=True)


def apply_mask(scene, source, selection_mask, mode, *, prepare_undo=False):
    target = ImageEditTarget.from_source(source, scene)
    with current_frame(source, scene.frame_current) as image:
        rgba = apply_alpha_mask(image_rgba(image), selection_mask, mode)
        result_image = create_image_edit_result(image, rgba)
    enable_alpha = result_image.alpha_mode in {"NONE", "CHANNEL_PACKED"}
    target.commit(result_image, prepare_undo=prepare_undo, show_alpha=enable_alpha)


def mask(source, points, *, mode=None):
    """Edit the current frame of an Image Empty and return the Empty.

    Supply polygon points in pixels from the top left. Mode is SET, EXTEND
    or SUBTRACT and defaults to the scene's Mask tool setting.
    """
    if not is_image_empty(source):
        raise ValueError("Mask requires an Image Empty")
    scene = bpy.context.scene
    if mode is None:
        mode = scene.anyimage_settings.mask_mode
    apply_mask(scene, source, _polygon_mask(source, SelectionPath(points)), mode, prepare_undo=True)
    push_edit_undo(Mask.bl_label)
    return source


class BrushPreview:
    """Cache fixed screen rows for a sealed stroke prefix and a movable tail."""

    rows_per_chunk = 32
    step = 2.0

    def __init__(self):
        self.prefix = {}
        self.tail = {}
        self.coverage = {}
        self.geometry = {}
        self.batches = {}
        self.shader = None
        self.count = 0
        self.key = None

    def update(self, path, radius):
        key = (len(path), tuple(path[-2:]), radius)
        if key == self.key:
            return
        self.key = key
        changed = set(self.tail)
        target = max(1, len(path) - 1)
        for index in range(self.count, target):
            polygons = (polygon_geometry.circle_vertices(path[0], radius),) if index == 0 else (
                polygon_geometry.brush_footprint_polygons(path[index - 1:index + 1], radius)[1:]
            )
            for row, intervals in polygon_geometry.scanline_union_rows(polygons, self.step).items():
                self.prefix[row] = polygon_geometry.merge_intervals((*self.prefix.get(row, ()), *intervals))
                changed.add(row)
        self.count = target
        self.tail = polygon_geometry.scanline_union_rows(
            polygon_geometry.brush_footprint_polygons(path[-2:], radius)[1:], self.step
        ) if len(path) > 1 else {}
        changed.update(self.tail)
        chunks = set()
        for row in changed:
            intervals = polygon_geometry.merge_intervals((*self.prefix.get(row, ()), *self.tail.get(row, ())))
            if intervals == self.coverage.get(row, ()):
                continue
            if intervals:
                self.coverage[row] = intervals
            else:
                self.coverage.pop(row, None)
            chunks.update((row // self.rows_per_chunk, (row + 1) // self.rows_per_chunk))
        for chunk in chunks:
            self.geometry[chunk] = self._chunk_geometry(chunk)
            self.batches.pop(chunk, None)

    def _chunk_geometry(self, chunk):
        first = chunk * self.rows_per_chunk
        bands = [
            (row * self.step, (row + 1) * self.step, self.coverage.get(row, ()))
            for row in range(first, first + self.rows_per_chunk)
        ]
        outline = []
        for start, end in polygon_geometry.scanline_edges(bands, self.coverage.get(first - 1, ())):
            offset = start[1] if start[0] == end[0] else start[0]
            outline.extend(polygon_geometry.dashed_line_segments((start, end), offset=offset))
        return polygon_geometry.scanline_band_triangles(bands), tuple(outline)

    def draw(self, color):
        import gpu
        from gpu_extras.batch import batch_for_shader

        if self.shader is None:
            self.shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        shader = self.shader
        gpu.state.blend_set("ALPHA")
        gpu.state.line_width_set(1.0)
        try:
            shader.bind()
            for chunk, (triangles, outline) in self.geometry.items():
                if chunk not in self.batches:
                    self.batches[chunk] = tuple(
                        batch_for_shader(shader, kind, {"pos": vertices}) if vertices else None
                        for kind, vertices in (("TRIS", triangles), ("LINES", outline))
                    )
                fill, line = self.batches[chunk]
                if fill is not None:
                    shader.uniform_float("color", color)
                    fill.draw(shader)
                if line is not None:
                    shader.uniform_float("color", (1.0, 1.0, 1.0, 0.9))
                    line.draw(shader)
        finally:
            gpu.state.blend_set("NONE")


class Mask(ImageGesture, bpy.types.Operator):
    bl_idname = "anyimage.mask"
    bl_label = "Edit Image Alpha"
    bl_description = "Hide or reveal image areas with a lasso, brush, or polyline."
    bl_options = {"UNDO"}
    finish_label = "Apply Mask"
    active_tool_id = bl_idname
    _brush_preview = None

    gesture: mask_gesture_property()
    mode: mask_mode_property()
    radius: mask_radius_property()

    def _read_gesture_settings(self, context):
        settings = context.scene.anyimage_settings
        self.gesture = str(settings.mask_gesture)
        self.mode = str(settings.mask_mode)
        self.radius = int(settings.mask_radius)

    def _submit_selection_path(self, context, event, source_object, selection_path):
        selection_mask = _polygon_mask(source_object, selection_path)
        return self._apply_mask(context, source_object, selection_mask)

    def _draw_preview(self, color):
        if self.gesture != "BRUSH":
            return super()._draw_preview(color)
        if self._brush_preview is None:
            self._brush_preview = BrushPreview()
        self._brush_preview.update(self._path, self.radius)
        self._brush_preview.draw(color)

    def _finish(self, context):
        self._brush_preview = None
        super()._finish(context)

    def _complete(self, context, event):
        if self.gesture != "BRUSH":
            return super()._complete(context, event)
        source_object = gesture_source(self)
        size = image_size(source_object.data)
        local_bounds = image_empty_bounds(source_object)
        selection_mask = rasterize_brush_path(
            size, self._path, self.radius,
            lambda path: screen_path_to_image_pixels(
                path, context.region, context.region_data, self._source_matrix, local_bounds, size,
                simplify=False,
            ),
        )
        self._finish(context)
        return self._apply_mask(context, source_object, selection_mask)

    def _apply_mask(self, context, source_object, selection_mask):
        try:
            apply_mask(context.scene, source_object, selection_mask, self.mode)
        except (RuntimeError, TypeError, ValueError) as error:
            report_image_edit_exception(self, error)
            return {"CANCELLED"}
        return {"FINISHED"}
