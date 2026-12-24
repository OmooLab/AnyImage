import bpy

from .features.cutout import Cutout, CutoutGesture
from .features.frame import Frame, FrameGesture
from .features.mask import Mask
from .features.rectify import Rectify


def ensure_mutable_object_tools():
    """Restore the list Blender edits when another add-on replaces it with a tuple."""
    toolbar = getattr(bpy.types, "VIEW3D_PT_tools_active", None)
    tools = getattr(toolbar, "_tools", {})
    if type(tools.get("OBJECT")) is tuple:
        tools["OBJECT"] = list(tools["OBJECT"])


def image_edit_keymap(operator_id, *events):
    return (
        *((operator_id, {"type": "LEFTMOUSE", "value": value}, None) for value in events),
        ("view3d.select", {"type": "LEFTMOUSE", "value": "CLICK"},
         {"properties": [("deselect_all", True)]}),
        ("view3d.select", {"type": "LEFTMOUSE", "value": "CLICK", "shift": True},
         {"properties": [("toggle", True)]}),
    )


class FrameTool(bpy.types.WorkSpaceTool):
    bl_space_type = "VIEW_3D"
    bl_context_mode = "OBJECT"
    bl_idname = Frame.bl_idname
    # Blender uses its Operator translation context for tool labels. The
    # zero-width suffix gives our short labels their own translation keys.
    bl_label = "Frame\u200b"
    bl_description = (
        "Draw a rectangle to combine selected images into one image from the current view."
    )
    bl_icon = "ops.sculpt.border_mask"
    bl_operator = FrameGesture.bl_idname
    bl_keymap = image_edit_keymap(FrameGesture.bl_idname, "CLICK_DRAG")


class MaskTool(bpy.types.WorkSpaceTool):
    bl_space_type = "VIEW_3D"
    bl_context_mode = "OBJECT"
    bl_idname = Mask.bl_idname
    bl_label = "Mask\u200b"
    bl_description = "Hide or reveal image areas with a lasso, brush, or polyline."
    bl_icon = "ops.sculpt.lasso_mask"
    bl_operator = Mask.bl_idname
    bl_cursor = "PAINT_CROSS"
    bl_keymap = image_edit_keymap(Mask.bl_idname, "PRESS", "CLICK_DRAG")

    def draw_settings(context, layout, _tool):
        settings = context.scene.anyimage_settings
        layout.prop(settings, "mask_gesture")
        layout.prop(settings, "mask_mode", expand=True, icon_only=True)
        if settings.mask_gesture == "BRUSH":
            layout.prop(settings, "mask_radius")


class RectifyTool(bpy.types.WorkSpaceTool):
    bl_space_type = "VIEW_3D"
    bl_context_mode = "OBJECT"
    bl_idname = Rectify.bl_idname
    bl_label = "Rectify"
    bl_description = (
        "Select four corners of an image area to correct its perspective into a rectangle."
    )
    bl_icon = "ops.sculpt.line_project"
    bl_operator = Rectify.bl_idname
    bl_keymap = image_edit_keymap(Rectify.bl_idname, "PRESS")


def draw_local_cutout_settings(layout, settings):
    layout.prop(settings, "cutout_edge_length")
    layout.prop(settings, "cutout_fine_outline")
    layout.prop(settings, "cutout_alpha_threshold")


class CutoutTool(bpy.types.WorkSpaceTool):
    bl_space_type = "VIEW_3D"
    bl_context_mode = "OBJECT"
    bl_idname = Cutout.bl_idname
    bl_label = "Cutout"
    bl_description = "Select an Image Empty area with a lasso or polyline to create a mesh"
    bl_icon = "ops.mesh.primitive_sphere_add_gizmo"
    bl_operator = CutoutGesture.bl_idname
    bl_keymap = image_edit_keymap(CutoutGesture.bl_idname, "PRESS", "CLICK_DRAG")

    def draw_settings(context, layout, _tool):
        settings = context.scene.anyimage_settings
        layout.prop(settings, "cutout_gesture")
        draw_local_cutout_settings(layout, settings)
