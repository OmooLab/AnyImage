"""Frame interaction, source preparation, and Blender image replacement."""

from contextlib import ExitStack, closing
from math import isfinite
from time import perf_counter

import bpy

from ...runtime import JobOperator, runtime
from ...common.animation import (
    current_frame, load_sequence, sequence_input_ready,
    result_playback, sequence_output, sequence_pixels, sequence_source,
)
from ...common.color_image import save_color_png
from ...common.conversion import require_single_scene
from ...common.hdr_image import save_hdr_image
from ...common.image import (
    create_linear_image_edit_result,
    crop_plane_bounds,
    image_empty_bounds,
    image_rgba,
    image_size,
    is_animated_image,
    is_image_empty,
    playback_frame,
    replace_image,
)
from ...common.image_target import explicit_image_owner, prepare_image_undo, push_edit_undo
from ...common.projective_image import premultiplied_rgba
from ...common.color_space import image_rgba_to_linear, linear_rgba_to_image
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
    image_frame_geometry,
)
from .compositing import composite_frame_blocks, composite_frame_pixels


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


def _validate_frame_scene(scene, objects):
    if scene != bpy.context.scene or any(scene.objects.get(obj.name) != obj for obj in objects):
        raise ValueError("Frame requires Image Empties in the current scene")
    for obj in objects:
        require_single_scene(obj)


def frame(source, bounds=None, *, layers=(), on_done=None):
    """Return a Job that frames an Image Empty and returns it.

    Bounds are (left, top, right, bottom) in source pixels from the top
    left, defaulting to the full image. Extra Image Empties in layers are
    projected onto the source plane and removed after a successful merge.
    """
    return runtime.submit(_frame_job(source, bounds, layers), on_done=on_done)


def _frame_job(source, bounds, layers):
    objects = (*layers, source)
    if not all(is_image_empty(obj) for obj in objects) or len(set(objects)) != len(objects):
        raise ValueError("Frame requires distinct Image Empties")
    _validate_frame_scene(bpy.context.scene, objects)
    for obj in objects:
        explicit_image_owner(obj)
    size = image_size(source.data)
    rect = (0, 0, *size) if bounds is None else tuple(map(float, bounds))
    left, top, right, bottom = rect
    if not all(map(isfinite, rect)) or right <= left or bottom <= top:
        raise ValueError("Invalid Frame bounds")
    if left >= size[0] or right <= 0 or top >= size[1] or bottom <= 0:
        raise ImageEditWarning("Frame does not overlap the active Image Empty")
    region_size = right - left, bottom - top
    quad = rectangle_screen_path((0, 0), region_size)
    if not quad:
        raise ValueError("Draw a larger frame")
    bpy.context.view_layer.update()
    crop = crop_plane_bounds(image_empty_bounds(source, size), rect, size)
    projection, view, matrix, display_size = image_frame_geometry(source.matrix_world, crop)
    sources = [
        frame_source_projection(
            projection, view, obj.matrix_world, image_empty_bounds(obj), region_size, perspective=False,
        )
        for obj in objects
    ]
    output_size = frame_output_size(quad, region_size, configured_max_frame_resolution(bpy.context))
    prepare_image_undo(*(obj.data for obj in objects))
    yield from _composite_frame(source, objects, sources, quad, output_size, matrix, display_size)
    push_edit_undo(FrameImages.bl_label)
    return source


def apply_frame(context, source_objects, frame_quad):
    """Bake selected projections into the active Image Empty."""
    active = context.active_object
    if active not in source_objects:
        raise ValueError("The active Image Empty is not a Frame source")
    _validate_frame_scene(bpy.context.scene, source_objects)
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
    depth_location = frame_depth_location(active_source, active_overlap, active.matrix_world.translation)
    matrix, display_size = frame_result_transform(
        frame_quad,
        depth_location,
        context.region,
        view3d,
        output_size,
    )
    sources = [
        active_source if obj == active else _project_frame_object(obj, view3d, region_size)
        for obj in source_objects
    ]
    return _composite_frame(active, source_objects, sources, frame_quad, output_size, matrix, display_size)


def _composite_frame(active, source_objects, sources, frame_quad, output_size, matrix, display_size):
    animations = {}
    buffers = {}
    animated = is_animated_image(active.data)
    for obj, source in zip(source_objects, sources):
        source.update(active=obj == active, name=obj.name)
        if animated and is_animated_image(obj.data):
            animations[obj] = sequence_source(obj.data, obj)
            continue
        key = obj if is_animated_image(obj.data) else obj.data
        if key not in buffers:
            with current_frame(obj) as image:
                buffers[key] = _frame_pixels(image, image_rgba(image), len(source_objects))
        source.update(buffers[key])

    if animated:
        yield from _composite_sequence(
            active, source_objects, sources, animations, frame_quad, output_size, matrix, display_size,
        )
    else:
        rgba = composite_frame_pixels(sources, frame_quad, output_size)
        result_image = create_linear_image_edit_result(active.data, rgba)
        _commit_frame(active, source_objects, result_image, matrix, display_size)


def _frame_pixels(image, pixels, layer_count):
    rgba = image_rgba_to_linear(image, pixels)
    buffers = {"rgba": rgba}
    if layer_count > 1:
        buffers["pixels"] = premultiplied_rgba(rgba)
    return buffers


def _frame_indices(media, scene_frames):
    start, _, _, cyclic = media["playback"]
    timing = start, 0, media["count"], cyclic
    for frame in scene_frames:
        yield playback_frame(timing, frame) - 1


def _composite_sequence(active, objects, sources, animations, quad, size, matrix, display_size):
    scene = bpy.context.scene
    media = animations[active]
    start = media["playback"][0]
    count = media["count"]
    label = bpy.app.translations.pgettext_iface("Frame Images")
    scene_frames = range(start, start + count)
    extension = "exr" if media["format"].is_float else "png"
    originals = [obj.data for obj in objects]
    with sequence_output(media, "frame", extension=extension) as paths:
        with ExitStack() as stack:
            layers = []
            for obj, source in zip(objects, sources):
                if obj in animations:
                    clip = animations[obj]
                    frames = sequence_pixels(clip, _frame_indices(clip, scene_frames))
                    layers.append((source, clip["format"], stack.enter_context(closing(frames))))
            for index, path in enumerate(paths):
                deadline = perf_counter() + 0.03
                for source, fmt, frames in layers:
                    source.update(_frame_pixels(fmt, next(frames), len(objects)))
                for rgba in composite_frame_blocks(sources, quad, size):
                    if perf_counter() >= deadline:
                        yield index / count, f"{label} {index}/{count}"
                        deadline = perf_counter() + 0.03
                if extension == "exr":
                    save_hdr_image(rgba, path)
                else:
                    save_color_png(linear_rgba_to_image(media["format"], rgba), path)
                yield (index + 1) / count, f"{label} {index + 1}/{count}"

        _validate_frame_scene(scene, objects)
        if any(obj.data != original for obj, original in zip(objects, originals)):
            raise ValueError("The selected Image Empties changed during Frame")
        for obj, clip in animations.items():
            if obj != active:
                result_playback(obj, clip)
        timing = result_playback(active, media)
        image = load_sequence(paths[0], active.data)
        _commit_frame(active, objects, image, matrix, display_size, timing)


def _commit_frame(active, source_objects, result_image, matrix, display_size, timing=None):
    old_matrix = active.matrix_world.copy()
    old_display_size = active.empty_display_size
    old_offset = tuple(active.empty_image_offset)
    try:
        active.matrix_world = matrix
        active.empty_display_size = display_size
        active.empty_image_offset = (-0.5, -0.5)
        replace_image(
            active, result_image, timing=timing,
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


class CompositeFrame(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.composite_frame"
    bl_label = "Frame Images"
    bl_options = {"INTERNAL", "UNDO"}

    bounds: bpy.props.FloatVectorProperty(size=4, options={"HIDDEN", "SKIP_SAVE"})

    def run(self, context):
        frame = rectangle_screen_path(self.bounds[:2], self.bounds[2:])
        if not frame:
            raise ValueError("Draw a larger frame")
        yield from apply_frame(context, selected_frame_sources(context), frame)


class FrameImages(bpy.types.Operator):
    bl_idname = "anyimage.frame_images"
    bl_label = "Frame Images"
    bl_description = "Draw a rectangle to combine selected images into one image from the current view."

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
        sources = self._sources
        # Clearing the drag hint restores Blender's header draw function.
        self._finish(context)
        try:
            self._cursor = mouse_position(event)
            frame = rectangle_screen_path(self._start, self._cursor)
            if not frame:
                return {"CANCELLED"}
            current = selected_frame_sources(context)
            if current[-1] != sources[-1] or set(current) != set(sources):
                raise ValueError("The selected Image Empties changed during Frame")
            image = current[-1].data
            # A still uses only the current frame of each video layer.
            if image.source == "SEQUENCE":
                image = next((obj.data for obj in current if obj.data.source == "MOVIE"), image)
            if not sequence_input_ready(self, image):
                return {"CANCELLED"}
            status = bpy.ops.anyimage.composite_frame("EXEC_DEFAULT", True, bounds=(*self._start, *self._cursor))
            return {"CANCELLED"} if "CANCELLED" in status else {"FINISHED"}
        except ReferenceError:
            self.report({"ERROR"}, "The selected Image Empties changed during Frame")
        except (OSError, RuntimeError, TypeError, ValueError) as error:
            report_image_edit_exception(self, error)
        return {"CANCELLED"}
