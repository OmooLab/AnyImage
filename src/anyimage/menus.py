import bpy
from .common.image_target import is_image_object
from .operators.seamless import (
    CreateSeamlessGroup, SetSeamlessGroup, group_crypto, members, seamless_groups, selected_names,
)
from .operators.convert_to_plane import ConvertToPlane
from .operators.extract_frames import ExtractFrames
from .operators.convert_to_world import ConvertToWorld
from .operators.color_match import MatchColorReference, SetColorReference
from .operators.bake_mesh import BakeMesh


def draw_image_menu_header(layout, context):
    layout.operator_context = "INVOKE_DEFAULT"
    if ExtractFrames.poll(context):
        layout.operator(ExtractFrames.bl_idname, icon="RENDER_ANIMATION")
        layout.separator()


def draw_color_actions(layout):
    layout.operator(SetColorReference.bl_idname, icon="EYEDROPPER")
    layout.operator(MatchColorReference.bl_idname, icon="COLOR")


class ImageMenuLite(bpy.types.Menu):
    bl_idname = "ANYIMAGE_MT_image_context"
    bl_label = "Any Image"

    def draw(self, context):
        layout = self.layout
        draw_image_menu_header(layout, context)
        layout.operator(ConvertToPlane.bl_idname, icon="IMAGE_PLANE")
        layout.operator(ConvertToWorld.bl_idname, icon="WORLD")
        draw_color_actions(layout)


class TextureNodeMenuLite(bpy.types.Menu):
    bl_idname = "ANYIMAGE_MT_texture_node_context"
    bl_label = "Any Image"

    def draw(self, context):
        draw_image_menu_header(self.layout, context)
        draw_color_actions(self.layout)
        if getattr(context, "area", None) and context.area.type == "VIEW_3D":
            self.layout.separator()
            self.layout.menu(SeamlessGroupMenu.bl_idname)


class ObjectMenuLite(bpy.types.Menu):
    bl_idname = "ANYIMAGE_MT_object_context"
    bl_label = "Any Image"

    def draw(self, context):
        layout = self.layout
        if is_image_object(context.object):
            draw_image_menu_header(layout, context)
            layout.operator(BakeMesh.bl_idname, icon="MESH_DATA")
            layout.separator()
            draw_color_actions(layout)
            layout.separator()
        layout.menu(SeamlessGroupMenu.bl_idname)


class SeamlessGroupMenu(bpy.types.Menu):
    bl_idname = "ANYIMAGE_MT_seamless_group"
    bl_label = "Seamless Groups"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = "INVOKE_DEFAULT"
        layout.operator(CreateSeamlessGroup.bl_idname, icon="ADD")
        groups = seamless_groups(context.scene)
        if not groups:
            return
        names = selected_names(context)
        layout.separator()
        for node, label in groups:
            crypto = group_crypto(node)
            joined = crypto and names <= members(crypto)
            row = layout.row()
            row.enabled = not joined
            icon = "CHECKMARK" if joined else "BLANK1"
            row.operator(SetSeamlessGroup.bl_idname, text=label, translate=False, icon=icon).node_name = node.name
        layout.operator(SetSeamlessGroup.bl_idname, text="None").node_name = ""
