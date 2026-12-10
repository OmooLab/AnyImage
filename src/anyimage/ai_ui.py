"""Full edition settings, menus, workspace tool and server panels."""

import bpy

from .common.image import image_size
from .common.image_target import editable_ai_image, is_image_object
from .menus import SeamlessGroupMenu, draw_color_actions
from .operators.convert_to_plane import ConvertToPlane
from .operators.extract_frames import ExtractFrames
from .operators.clean_sequences import CleanUnusedSequences
from .operators.convert_to_world import ConvertToWorld
from .operators.bake_mesh import BakeMesh
from .operators.ai_setup import OpenAIEnvironmentSettings, SetupAIServer, UnloadModels, draw_ai_setup
from .operators.convert_to_panorama import ConvertToPanorama
from .operators.depth_plane import ConvertToDepthPlane, ConvertToReliefPlane
from .operators.remove_background import RemoveImageBackground
from .operators.upscale import UpscaleImage, upscale_output_size
from .properties import SettingsLite
from .tools import CutoutTool as SharedCutoutTool
from .runtime import runtime
from .server.model_catalog import DOWNLOADABLE_MODELS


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
    layout.operator_context = "INVOKE_DEFAULT"
    layout.operator(RemoveImageBackground.bl_idname, icon="IMAGE_ALPHA")
    layout.operator(
        UpscaleImage.bl_idname,
        text=upscale_menu_label(context),
        icon="FULLSCREEN_ENTER",
    )
    draw_color_actions(layout)
    layout.separator()
    if seamless:
        layout.menu(SeamlessGroupMenu.bl_idname)
        layout.separator()
    if draw_ai_setup(layout)["ready"]:
        layout.operator(OpenAIEnvironmentSettings.bl_idname, icon="PREFERENCES")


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


class Settings(SettingsLite):
    cutout_generate_normal: bpy.props.BoolProperty(
        name="Normal Map",
        description=(
            "Generate a normal map to add surface detail under lighting for Flat and Solid shapes. "
            "Depth Solid and Depth Symmetry always generate normal maps."
        ),
        default=False,
    )


class CutoutTool(SharedCutoutTool):
    def draw_settings(context, layout, tool):
        SharedCutoutTool.draw_settings(context, layout, tool)
        status = draw_ai_setup(layout)
        row = layout.row()
        row.enabled = status["ready"]
        row.prop(context.scene.anyimage_settings, "cutout_generate_normal")


class ServerPanel(bpy.types.Panel):
    bl_label = "AI Server"
    bl_idname = "ANYIMAGE_PT_server"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Any Image"
    bl_order = 0

    def draw(self, _context):
        layout = self.layout
        runtime.draw_server_controls(layout, setup_operator=SetupAIServer.bl_idname)
        runtime.draw_jobs(layout)
        if not runtime.is_ready():
            return

        cached = runtime.resource("model_manager").get("loaded", {})
        slots = (
            (cached.get("geometry"), "Depth & Normal Model"),
            (cached.get("background"), "Remove Background"),
            (cached.get("upscale"), "Upscale Image"),
        )
        cached_row = layout.row(align=True)
        cached_row.label(text="Models Loaded")
        if any(name for name, _ in slots):
            clear = cached_row.row(align=True)
            clear.enabled = runtime.state() == "IDLE"
            clear.operator(UnloadModels.bl_idname, text="Unload", icon="TRASH")
        cached_list = layout.column(align=True)
        translate = bpy.app.translations.pgettext_iface
        for name, job in slots:
            model = DOWNLOADABLE_MODELS.get(name)
            label = translate(job)
            if model and model.tier:
                label = translate("{job}  [ {tier} ]").format(job=label, tier=model.tier)
            icon = "RADIOBUT_ON" if name else "RADIOBUT_OFF"
            cached_list.row(align=True).label(text=label, translate=False, icon=icon)


class DangerZonePanel(bpy.types.Panel):
    bl_label = "Danger Zone"
    bl_idname = "ANYIMAGE_PT_danger_zone"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Any Image"
    bl_order = 100
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, _context):
        column = self.layout.column()
        column.operator_context = "INVOKE_DEFAULT"
        column.operator("anyimage.clear_job_files", icon="TRASH")
        column.operator(CleanUnusedSequences.bl_idname, icon="TRASH")
