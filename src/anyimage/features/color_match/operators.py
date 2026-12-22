"""Apply one scene color reference to image targets."""

import time

import bpy
import numpy as np

from ...runtime import JobOperator, runtime
from ...common.animation import (
    current_frame, save_frames, sequence_input_ready, sequence_pixels, sequence_source,
)
from .matching import (
    COLOR_LIMITS,
    DEFAULT_COLOR,
    DEFAULT_LIGHTNESS,
    LIGHTNESS_LIMITS,
    apply_color_match,
    build_color_mapping,
    build_color_match,
    resize_rgba_proxy,
)
from .reference import get_color_reference, invalidate_color_reference
from ...common.color_space import image_rgba_to_linear, linear_rgba_to_image
from ...common.image import (
    assign_owner_image,
    byte_pixels,
    image_content_signature,
    TEMPORARY_IMAGE_PREVIEW_PROPERTY,
    create_image_edit_result,
    create_linear_image_edit_result,
    image_rgba,
    is_static_image,
    is_animated_image,
    owner_image,
)
from ...common.image_target import (
    ImageEditTarget,
    explicit_image_owner,
    material_has_other_object_user,
    editable_image,
    image_edit_owner,
    push_edit_undo,
)
from ...common.jobs import submit_failed
from ...common.tool_status import draw_tool_status
from ...common.viewport import drawing_in_region
from ...common.image_preview import draw_preview_caption


def _live_datablock(block):
    """Return None when Blender has removed a preview datablock."""
    try:
        return block if block is not None and block.as_pointer() else None
    except ReferenceError:
        return None


def draw_match_status(header, _context):
    draw_tool_status(
        header.layout,
        ("Confirm", "LEFTMOUSE"),
        ("Cancel", "RIGHTMOUSE"),
        ("Fine Adjustment", "LEFT_SHIFT"),
    )


def current_color_reference(scene):
    """Return the current Scene color reference when it remains valid."""
    settings = getattr(scene, "anyimage_settings", None)
    reference = getattr(settings, "color_reference", None)
    return reference if is_static_image(reference) else None


def _prepare_match_reference(reference, target_image):
    if reference is None:
        raise ValueError("Set a color reference before matching")
    if reference == target_image:
        raise ValueError("The color reference and target must be different images")
    prepared = get_color_reference(reference, refresh=True)
    if prepared.transfer is None:
        raise ValueError("The color reference contains no visible pixels")
    return prepared


def _match_pixels(image, linear, mapping, color, lightness):
    matched = np.empty_like(linear)
    rows = max(1, 65536 // linear.shape[1])
    for top in range(0, len(linear), rows):
        block = linear[top:top + rows]
        match = build_color_match(mapping, block, target_float=image.is_float, match_lightness=bool(lightness))
        matched[top:top + rows] = apply_color_match(match, color=color, lightness=lightness)
    return matched


def _matched_frames(source, mapping, color, lightness):
    fmt = source["format"]
    for rgba in sequence_pixels(source):
        linear = image_rgba_to_linear(fmt, rgba)
        matched = _match_pixels(fmt, linear, mapping, color, lightness)
        yield matched if fmt.is_float else byte_pixels(linear_rgba_to_image(fmt, matched))


class MatchColorSequence(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.match_color_sequence"
    bl_label = "Match Color Reference"
    bl_options = {"INTERNAL", "UNDO"}

    color: bpy.props.FloatProperty(default=DEFAULT_COLOR, options={"HIDDEN", "SKIP_SAVE"})
    lightness: bpy.props.FloatProperty(default=DEFAULT_LIGHTNESS, options={"HIDDEN", "SKIP_SAVE"})

    def bind(self, context):
        self._target = ImageEditTarget.bind(context)
        self._reference = current_color_reference(context.scene)
        self._scene_frame = context.scene.frame_current

    def run(self):
        yield from _match_color_ref_job(
            self._target, self._reference, self._scene_frame, self.color, self.lightness,
        )


def _start_sequence_match(color, lightness):
    status = bpy.ops.anyimage.match_color_sequence("EXEC_DEFAULT", True, color=color, lightness=lightness)
    return {"CANCELLED"} if "CANCELLED" in status else {"FINISHED"}


def _set_color_ref(scene, owner):
    image = owner_image(owner)
    if is_animated_image(image):
        with current_frame(owner, scene.frame_current) as frame:
            image = create_image_edit_result(frame, image_rgba(frame))
        try:
            image.pack()
        except Exception:
            bpy.data.images.remove(image)
            raise
    invalidate_color_reference(image)
    scene.anyimage_settings.color_reference = image


def set_color_ref(target):
    """Set the scene reference from the current frame and return the object or texture node."""
    scene = bpy.context.scene
    _set_color_ref(scene, explicit_image_owner(target, scene))
    return target


class SetColorRef(bpy.types.Operator):
    bl_idname = "anyimage.set_color_ref"
    bl_label = "Set Color Reference"

    @classmethod
    def poll(cls, context):
        return editable_image(context) is not None

    def execute(self, context):
        try:
            _set_color_ref(context.scene, image_edit_owner(context))
        except (RuntimeError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


def _match_input(target, reference, scene_frame):
    reference = _prepare_match_reference(reference, target.image)
    with current_frame(target.owner, scene_frame) as frame:
        linear = image_rgba_to_linear(frame, image_rgba(frame))
    return build_color_mapping(reference.transfer, linear), linear


def _match_still(target, linear, mapping, color, lightness, *, prepare_undo=False):
    matched = _match_pixels(target.image, linear, mapping, color, lightness)
    target.commit(create_linear_image_edit_result(target.image, matched), prepare_undo=prepare_undo)


def match_color_ref(target, *, color=DEFAULT_COLOR, lightness=DEFAULT_LIGHTNESS, on_done=None):
    """Return a Job matching an image or sequence to the scene reference and returning the edited target.

    Color and lightness each range from 0 to 1. Extract movie frames before matching.
    """
    try:
        scene = bpy.context.scene
        if not (COLOR_LIMITS[0] <= color <= COLOR_LIMITS[1]
                and LIGHTNESS_LIMITS[0] <= lightness <= LIGHTNESS_LIMITS[1]):
            raise ValueError("Color and lightness must be between 0 and 1")
        if not color and not lightness:
            steps = _unchanged_match(target, explicit_image_owner(target, scene))
        else:
            binding = ImageEditTarget.from_source(target, scene)
            steps = _match_color_ref_job(
                binding, current_color_reference(scene), scene.frame_current, color, lightness, prepare_undo=True,
            )
    except Exception as error:
        return submit_failed(error, on_done)
    return runtime.submit(steps, on_done=on_done)


def _unchanged_match(target, owner):
    """Validate the input without tagging a texture node for editing."""
    yield from ()
    sequence_source(owner_image(owner), owner)
    return target


def _match_color_ref_job(target, reference, scene_frame, color, lightness, *, prepare_undo=False):
    source = sequence_source(target.image, target.owner)
    mapping, linear = _match_input(target, reference, scene_frame)
    if source:
        del linear
        frames = _matched_frames(source, mapping, color, lightness)
        yield from save_frames(target, source, frames, "match")
    else:
        _match_still(target, linear, mapping, color, lightness, prepare_undo=prepare_undo)
    if prepare_undo:
        push_edit_undo(MatchColorRef.bl_label)
    return target.source


class MatchColorRef(bpy.types.Operator):
    bl_idname = "anyimage.match_color_ref"
    bl_label = "Match Color Reference"
    bl_description = "Match this image to the current color reference"
    bl_options = {"UNDO"}

    _MOUSE_SCALE = 0.0025
    _PRECISE_SCALE = 0.2
    _PREVIEW_INTERVAL = 1.0 / 15.0

    @classmethod
    def poll(cls, context):
        reference = current_color_reference(context.scene)
        target = editable_image(context)
        return (
            reference is not None
            and target is not None
            and target != reference
        )

    def execute(self, context):
        """Apply the default full-resolution match for direct execution."""
        try:
            image = editable_image(context)
            if not sequence_input_ready(self, image):
                return {"CANCELLED"}
            if is_animated_image(image):
                return _start_sequence_match(DEFAULT_COLOR, DEFAULT_LIGHTNESS)
            target = ImageEditTarget.bind(context)
            mapping, linear = _match_input(target, current_color_reference(context.scene), context.scene.frame_current)
            _match_still(target, linear, mapping, DEFAULT_COLOR, DEFAULT_LIGHTNESS)
        except (ReferenceError, RuntimeError, TypeError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}

    def invoke(self, context, event):
        """Start an interactive proxy preview."""
        image = editable_image(context)
        if not sequence_input_ready(self, image):
            return {"CANCELLED"}
        self._preview_image = None
        space = context.space_data
        self._preview_world = space.id if getattr(space, "shader_type", None) == "WORLD" else None
        self._preview_material = None
        self._preview_owner = None
        self._handle = None
        self._space_type = None
        self._status_workspace = None
        self._timer = None
        self._window_manager = context.window_manager
        try:
            self._target = ImageEditTarget.bind(context)
            self._reference = _prepare_match_reference(current_color_reference(context.scene), self._target.image)
            self._color = DEFAULT_COLOR
            self._lightness = DEFAULT_LIGHTNESS
            with current_frame(self._target.owner, context.scene.frame_current) as frame:
                rgba = image_rgba(frame)
                self._preview_signature = image_content_signature(frame, rgba)
                linear = image_rgba_to_linear(frame, rgba)
                self._mapping = build_color_mapping(self._reference.transfer, linear)
                self._preview_match = build_color_match(
                    self._mapping, resize_rgba_proxy(linear), target_float=frame.is_float,
                )
                self._update_preview(frame)
            self._mouse_x = event.mouse_x
            self._mouse_y = event.mouse_y
            self._last_preview_time = time.perf_counter()
            self._preview_dirty = False
            self._area = getattr(context, "area", None)
            self._add_preview_handler(context)
            self._timer = context.window_manager.event_timer_add(
                self._PREVIEW_INTERVAL, window=context.window,
            )
            context.window_manager.modal_handler_add(self)
            context.workspace.status_text_set(draw_match_status)
            self._status_workspace = context.workspace
            self._tag_redraw()
            return {"RUNNING_MODAL"}
        except (RuntimeError, TypeError, ValueError) as error:
            self._finish()
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

    def modal(self, context, event):
        """Adjust the preview or resolve the transaction."""
        if event.value == "PRESS" and event.type in {"RIGHTMOUSE", "ESC"}:
            self._finish()
            return {"CANCELLED"}
        if event.value == "PRESS" and event.type in {"LEFTMOUSE", "RET", "NUMPAD_ENTER"}:
            try:
                self._restore_preview()
                return self._confirm_preview(context)
            except (ReferenceError, RuntimeError, TypeError, ValueError) as error:
                self.report({"ERROR"}, str(error))
                return {"CANCELLED"}
            finally:
                self._finish()
        if event.type not in {"MOUSEMOVE", "TIMER"}:
            return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE":
            scale = self._MOUSE_SCALE * (
                self._PRECISE_SCALE if getattr(event, "shift", False) else 1.0
            )
            color = float(np.clip(
                self._color + (event.mouse_x - self._mouse_x) * scale, *COLOR_LIMITS,
            ))
            lightness = float(np.clip(
                self._lightness + (event.mouse_y - self._mouse_y) * scale, *LIGHTNESS_LIMITS,
            ))
            self._preview_dirty |= color != self._color or lightness != self._lightness
            self._color = color
            self._lightness = lightness
            self._mouse_x = event.mouse_x
            self._mouse_y = event.mouse_y
        now = time.perf_counter()
        if self._preview_dirty and now - self._last_preview_time >= self._PREVIEW_INTERVAL:
            try:
                self._update_preview(self._preview_image)
            except (ReferenceError, RuntimeError, TypeError, ValueError) as error:
                self._finish()
                self.report({"ERROR"}, str(error))
                return {"CANCELLED"}
            self._last_preview_time = now
            self._preview_dirty = False
        elif event.type == "TIMER":
            return {"RUNNING_MODAL"}
        self._tag_redraw()
        return {"RUNNING_MODAL"}

    def _update_preview(self, frame):
        target = self._target
        matched = apply_color_match(
            self._preview_match, color=self._color, lightness=self._lightness,
        )
        rgba = linear_rgba_to_image(frame, matched)
        if self._preview_image is not None:
            self._preview_image.pixels.foreach_set(rgba[::-1].ravel())
            self._preview_image.update()
            if self._preview_world is not None:
                self._preview_image.update_tag()
                self._preview_world.update_tag()
            return
        self._preview_image = create_image_edit_result(frame, rgba)
        self._preview_image[TEMPORARY_IMAGE_PREVIEW_PROPERTY] = True
        owner = target.owner
        self._original_image = owner_image(owner)
        if target.object_owner is not None and material_has_other_object_user(target.material, target.object_owner):
            self._original_material = target.material
            self._preview_material = self._original_material.copy()
            owner = self._preview_material.node_tree.nodes[owner.name]
            slot = target.object_owner.material_slots[target.material_slot]
            self._original_slot_link = slot.link
            slot.link = "OBJECT"
            slot.material = self._preview_material
        self._preview_owner = owner
        assign_owner_image(owner, self._preview_image)
        if self._preview_world is not None:
            self._preview_world.update_tag()

    def _restore_preview(self):
        if self._preview_image is None:
            return
        target = self._target
        image = _live_datablock(self._preview_image)
        material = _live_datablock(self._preview_material)
        try:
            if self._preview_material is not None:
                slots = target.object_owner.material_slots
                if target.material_slot < len(slots) and slots[target.material_slot].material == material:
                    slot = slots[target.material_slot]
                    slot.material = self._original_material
                    slot.link = self._original_slot_link
            elif self._preview_owner is not None and owner_image(self._preview_owner) == image:
                assign_owner_image(self._preview_owner, self._original_image)
        except ReferenceError:
            pass
        finally:
            if material is not None and not material.users:
                bpy.data.materials.remove(material)
            if image is not None:
                bpy.data.images.remove(image)
            self._preview_material = self._preview_owner = self._preview_image = None
            self._original_material = self._original_image = None
            if _live_datablock(self._preview_world) is not None:
                self._preview_world.update_tag()

    def cancel(self, context):
        self._finish()

    def _confirm_preview(self, context):
        reference = current_color_reference(context.scene)
        if reference != self._reference.image:
            raise RuntimeError("The color reference changed during preview")
        prepared = _prepare_match_reference(reference, self._target.image)
        if (prepared.content_digest != self._reference.content_digest
                or prepared.metadata != self._reference.metadata):
            raise RuntimeError("The color reference changed during preview")
        image = self._target.image
        with current_frame(self._target.owner, context.scene.frame_current) as frame:
            rgba = image_rgba(frame)
            if image_content_signature(frame, rgba) != self._preview_signature:
                raise RuntimeError("The source image content or settings have changed")
        if self._color == 0.0 and self._lightness == 0.0:
            return {"FINISHED"}
        if is_animated_image(image):
            if ImageEditTarget.bind(context) != self._target:
                raise RuntimeError("The source image target is no longer available or has changed")
            return _start_sequence_match(self._color, self._lightness)
        linear = image_rgba_to_linear(image, rgba)
        _match_still(self._target, linear, self._mapping, self._color, self._lightness)
        return {"FINISHED"}

    def _draw_overlay(self):
        if self._preview_image is None or not drawing_in_region(
            self._area_pointer, self._region_pointer
        ):
            return
        draw_preview_caption(
            bpy.context.region,
            bpy.app.translations.pgettext_iface(
                "Color {color:.0f}% | Lightness {lightness:.0f}%"
            ).format(color=self._color * 100, lightness=self._lightness * 100),
        )

    def _add_preview_handler(self, context):
        area = getattr(context, "area", None)
        region = getattr(context, "region", None)
        space_type = type(getattr(context, "space_data", None))
        add_handler = getattr(space_type, "draw_handler_add", None)
        if area is None or region is None or not callable(add_handler):
            return
        self._area_pointer = area.as_pointer()
        self._region_pointer = region.as_pointer()
        self._space_type = space_type
        self._handle = add_handler(
            self._draw_overlay, (), "WINDOW", "POST_PIXEL"
        )

    def _tag_redraw(self):
        area = getattr(self, "_area", None)
        if area is not None and hasattr(area, "tag_redraw"):
            area.tag_redraw()
        if self._preview_world is not None:
            for window in self._window_manager.windows:
                for viewport in window.screen.areas:
                    if viewport.type == "VIEW_3D":
                        viewport.tag_redraw()

    def _finish(self):
        if self._status_workspace is not None:
            self._status_workspace.status_text_set(None)
            self._status_workspace = None
        self._restore_preview()
        self._preview_match = None
        self._mapping = None
        self._reference = None
        self._target = None
        if self._timer is not None:
            self._window_manager.event_timer_remove(self._timer)
            self._timer = None
        if self._handle is not None:
            self._space_type.draw_handler_remove(self._handle, "WINDOW")
            self._handle = None
        self._preview_signature = None
        self._tag_redraw()
