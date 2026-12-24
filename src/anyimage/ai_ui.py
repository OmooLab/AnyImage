"""Full edition settings, menus, workspace tool and server panels."""

import bpy

from .ai_preferences import configured_model, tripo_enabled
from .common.image import image_size
from .common.image_target import editable_image, is_image_object
from .menus import SeamlessGroupMenu, draw_color_actions, draw_image_menu_header
from .features.to_plane import ToPlane
from .features.sequences import CleanUnusedSequences
from .features.to_world import ToWorld
from .features.bake_mesh import BakeMesh
from .features.ai_setup import OpenAIEnvironmentSettings, SetupAIServer, UnloadModels
from .features.cutout.tripo import SMART_LOW_POLY_CREDITS, TRIPO_MODELS, TRIPO_MODEL_ITEMS
from .features.to_panorama import ToPanorama
from .features.to_depth_plane import ToDepthPlane, ToReliefPlane
from .features.remove_bg import RemoveBg
from .features.upscale import Upscale, upscale_output_size
from .properties import SettingsLite
from .tools import CutoutTool as SharedCutoutTool, draw_local_cutout_settings
from .runtime import model_available, runtime
from .server.model_catalog import DOWNLOADABLE_MODELS, MOGE_MODELS


class ImageMenu(bpy.types.Menu):
    bl_idname = "ANYIMAGE_MT_image_context"
    bl_label = "Any Image"

    def draw(self, context):
        layout = self.layout
        draw_image_menu_header(layout, context)
        layout.operator(ToPlane.bl_idname, icon="IMAGE_PLANE")
        layout.operator(ToDepthPlane.bl_idname, icon="MOD_DISPLACE")
        layout.operator(ToReliefPlane.bl_idname, icon="MOD_DISPLACE")
        layout.operator(ToPanorama.bl_idname, icon="SPHERE")
        layout.operator(ToWorld.bl_idname, icon="WORLD")
        layout.separator()
        draw_image_actions(layout, context)


class TextureNodeMenu(bpy.types.Menu):
    bl_idname = "ANYIMAGE_MT_texture_node_context"
    bl_label = "Any Image"

    def draw(self, context):
        draw_image_menu_header(self.layout, context)
        area = getattr(context, "area", None)
        draw_image_actions(self.layout, context, seamless=area and area.type == "VIEW_3D")


class ObjectMenu(bpy.types.Menu):
    bl_idname = "ANYIMAGE_MT_object_context"
    bl_label = "Any Image"

    def draw(self, context):
        layout = self.layout
        if is_image_object(context.object):
            draw_image_menu_header(layout, context)
            layout.operator(BakeMesh.bl_idname, icon="MESH_DATA")
            layout.separator()
            draw_image_actions(layout, context, seamless=True)
        else:
            layout.menu(SeamlessGroupMenu.bl_idname)


def draw_image_actions(layout, context, *, seamless=False):
    layout.operator(RemoveBg.bl_idname, icon="IMAGE_ALPHA")
    layout.operator(
        Upscale.bl_idname,
        text=upscale_menu_label(context),
        icon="FULLSCREEN_ENTER",
    )
    draw_color_actions(layout)
    layout.separator()
    if seamless:
        layout.menu(SeamlessGroupMenu.bl_idname)
        layout.separator()
    if runtime.is_ready():
        layout.operator(OpenAIEnvironmentSettings.bl_idname, icon="PREFERENCES")
    else:
        layout.operator(SetupAIServer.bl_idname, icon="IMPORT")


def upscale_menu_label(context):
    try:
        output_size = upscale_output_size(image_size(editable_image(context)))
    except ValueError:
        return "Upscale"
    if output_size is None:
        return "Upscale"
    width, height = output_size
    return bpy.app.translations.pgettext_iface("Upscale ({width} × {height})").format(
        width=width,
        height=height,
    )


def cutout_model_items(_settings, context):
    items = [(m.key, m.tier, m.label, m.enum_value) for m in MOGE_MODELS.values() if model_available(m.key)]
    # The fallback must always be local, even when only Tripo is available.
    if not items:
        items.append(("NONE", "Local", "", -1))
    if tripo_enabled(context):
        items.extend(TRIPO_MODEL_ITEMS)
    return items


def get_cutout_model(settings):
    available = [value for _, _, _, value in cutout_model_items(settings, None)]
    selected = settings.get("cutout_model")
    if selected in available:
        return selected
    preferred = MOGE_MODELS[configured_model("geometry_model")].enum_value
    return preferred if preferred in available else available[0]


def set_cutout_model(settings, value):
    preferred = configured_model("geometry_model")
    if value != MOGE_MODELS[preferred].enum_value:
        settings["cutout_model"] = value
    elif "cutout_model" in settings:
        del settings["cutout_model"]


class Settings(SettingsLite):
    cutout_model: bpy.props.EnumProperty(
        name="Model",
        description="Select the default model to follow Preferences",
        items=cutout_model_items,
        get=get_cutout_model,
        set=set_cutout_model,
        options=set(),
    )

    cutout_generate_normal: bpy.props.BoolProperty(
        name="Normal Map",
        description="Generate normals for Flat and Solid. Depth shapes always include normals",
        default=False,
    )

    cutout_tripo_pbr: bpy.props.BoolProperty(
        name="PBR",
        description="Turn off to keep available normal maps and derive roughness with O Texture to Layer",
        default=True,
    )
    cutout_tripo_delight: bpy.props.BoolProperty(
        name="Delight",
        description="Remove lighting from the reference image and skip color compensation on import",
        default=False,
    )
    cutout_tripo_smart_low_poly: bpy.props.BoolProperty(
        name="Smart Low Poly",
        description=f"Generate a low-poly triangle mesh for {SMART_LOW_POLY_CREDITS} additional Tripo credits",
        default=False,
    )


class CutoutTool(SharedCutoutTool):
    def draw_settings(context, layout, _tool):
        settings = context.scene.anyimage_settings
        layout.prop(settings, "cutout_gesture")
        model = settings.cutout_model
        if model != "NONE" or tripo_enabled(context):
            layout.prop(settings, "cutout_model")
        if model in TRIPO_MODELS:
            layout.prop(settings, "cutout_tripo_pbr")
            layout.prop(settings, "cutout_tripo_delight")
            if TRIPO_MODELS[model].supports_smart_low_poly:
                layout.prop(settings, "cutout_tripo_smart_low_poly")
            return
        draw_local_cutout_settings(layout, settings)
        environment_ready = runtime.is_ready()
        if not environment_ready:
            layout.operator(SetupAIServer.bl_idname, icon="IMPORT")
        elif model == "NONE":
            layout.operator(OpenAIEnvironmentSettings.bl_idname, icon="PREFERENCES")
        row = layout.row()
        row.enabled = environment_ready and model != "NONE"
        row.prop(settings, "cutout_generate_normal")


class ServerPanel(bpy.types.Panel):
    bl_label = "Server"
    bl_idname = "ANYIMAGE_PT_server"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Any Image"
    bl_order = 1

    def draw(self, _context):
        layout = self.layout
        layout.operator(OpenAIEnvironmentSettings.bl_idname, icon="PREFERENCES")
        runtime.draw_server_controls(layout, setup_operator=SetupAIServer.bl_idname)
        if not runtime.is_ready():
            return

        cached = runtime.resource("model_manager").get("loaded", {})
        if not any(cached.values()):
            return
        slots = (
            (cached.get("geometry"), "Depth & Normal Model"),
            (cached.get("background"), "Remove Background"),
            (cached.get("upscale"), "Upscale Image"),
        )
        cached_row = layout.row(align=True)
        cached_row.label(text="Models Loaded")
        cached_row.operator(UnloadModels.bl_idname, text="Unload", icon="TRASH")
        cached_list = layout.column(align=True)
        translate = bpy.app.translations.pgettext_iface
        for name, job in slots:
            if not name:
                continue
            model = DOWNLOADABLE_MODELS.get(name)
            label = translate(job)
            if model and model.tier:
                label = translate("{job}  [ {tier} ]").format(job=label, tier=model.tier)
            cached_list.row(align=True).label(text=label, translate=False, icon="RADIOBUT_ON")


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
