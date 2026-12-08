import bpy
from .common.animation import image_size
from .common.image_target import is_image_object
from .menus import SeamlessGroupMenu

from .common.image_target import editable_ai_image
from .operators.convert_to_plane import ConvertToPlane
from .operators.extract_frames import ExtractFrames
from .operators.convert_to_world import ConvertToWorld
from .operators.color_match import MatchColorReference, SetColorReference
from .operators.bake_mesh import BakeMesh
from .operators.ai_setup import OpenAIEnvironmentSettings
from .operators.convert_to_panorama import ConvertToPanorama
from .operators.depth_plane import ConvertToDepthPlane, ConvertToReliefPlane
from .operators.remove_background import RemoveImageBackground
from .operators.upscale import UpscaleImage
from .operators.upscale import upscale_output_size


class ImageMenu(bpy.types.Menu):
    bl_idname = "ANYIMAGE_MT_image_context"
    bl_label = "Any Image"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = "INVOKE_DEFAULT"
        if ExtractFrames.poll(context):
            layout.operator(ExtractFrames.bl_idname, icon="RENDER_ANIMATION")
            layout.separator()
        layout.operator(ConvertToPlane.bl_idname, icon="IMAGE_PLANE")
        layout.operator(ConvertToDepthPlane.bl_idname, icon="MOD_DISPLACE")
        layout.operator(ConvertToReliefPlane.bl_idname, icon="MOD_DISPLACE")
        layout.operator(ConvertToPanorama.bl_idname, icon="SPHERE")
        layout.operator(ConvertToWorld.bl_idname, icon="WORLD")
        layout.separator()
        draw_image_actions(layout, context)


class TextureNodeMenu(bpy.types.Menu):
    bl_idname = "ANYIMAGE_MT_texture_node_context"
    bl_label = "Any Image"

    def draw(self, context):
        area = getattr(context, "area", None)
        draw_image_actions(self.layout, context, seamless=area and area.type == "VIEW_3D")


class ObjectMenu(bpy.types.Menu):
    bl_idname = "ANYIMAGE_MT_object_context"
    bl_label = "Any Image"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = "INVOKE_DEFAULT"
        if is_image_object(context.object):
            layout.operator(BakeMesh.bl_idname, icon="MESH_DATA")
            layout.separator()
            draw_image_actions(layout, context, seamless=True)
        else:
            layout.menu(SeamlessGroupMenu.bl_idname)


def draw_image_actions(layout, context, *, seamless=False):
    from .common.ai import draw_ai_setup

    layout.operator_context = "INVOKE_DEFAULT"
    layout.operator(
        RemoveImageBackground.bl_idname,
        icon="IMAGE_ALPHA",
    )
    layout.operator(
        UpscaleImage.bl_idname,
        text=upscale_menu_label(context),
        icon="FULLSCREEN_ENTER",
    )
    layout.operator(SetColorReference.bl_idname, icon="EYEDROPPER")
    layout.operator(MatchColorReference.bl_idname, icon="COLOR")
    layout.separator()
    if seamless:
        layout.menu(SeamlessGroupMenu.bl_idname)
        layout.separator()
    status = draw_ai_setup(layout)
    if status["ready"]:
        layout.operator(
            OpenAIEnvironmentSettings.bl_idname,
            icon="PREFERENCES",
        )


def upscale_menu_label(context):
    try:
        output_size = upscale_output_size(image_size(editable_ai_image(context)))
    except ValueError:
        return "Upscale"
    if output_size is None:
        return "Upscale"
    width, height = output_size
    return bpy.app.translations.pgettext_iface("Upscale ({width} × {height})").format(
        width=width,
        height=height,
    )
