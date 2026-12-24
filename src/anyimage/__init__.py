"""Register and unregister the full edition."""

import bpy

from . import keymaps
from .runtime import runtime
from .common.image import is_image_empty
from .common.image_target import active_texture_node, is_image_object, object_image_texture
from .features.bake_mesh import BakeMesh
from .features.clipboard import PasteClipboardImage
from .features.color_match import MatchColorRef, MatchColorSequence, SetColorRef
from .features.color_match.reference import register_color_references, unregister_color_references
from .features.frame import Frame, FrameGesture
from .features.mask import Mask
from .features.rectify import Rectify
from .features.seamless import OBJECT_TYPES, CreateSeamlessGroup, SetSeamlessGroup
from .features.sequences import CleanUnusedSequences, ExtractFrames
from .features.to_plane import ToPlane
from .features.to_world import ToWorld
from .features.ai_setup import DownloadModel, OpenAIEnvironmentSettings, SetupAIServer, UnloadModels
from .features.cutout import Cutout
from .features.cutout.ai_operators import CutoutAI, CutoutGesture, GenerateTripoModel
from .features.to_depth_plane import ToDepthPlane, ToReliefPlane
from .features.to_panorama import ToPanorama
from .features.remove_bg import RemoveBg
from .features.upscale import Upscale
from .ai_preferences import Preferences
from .ai_ui import CutoutTool, DangerZonePanel, ImageMenu, ObjectMenu, ServerPanel, Settings, TextureNodeMenu
from .menus import SeamlessGroupMenu
from .panels import (
    ColorMatchPanel, JobsPanel, SeamlessGroupsPanel, redraw_seamless_groups, subscribe_seamless_names,
)
from .tools import FrameTool, MaskTool, RectifyTool, ensure_mutable_object_tools
from .translations import (
    build_translations,
    COMMON,
    CLIPBOARD,
    COLOR,
    FRAME,
    RECTIFY,
    MASK,
    CUTOUT,
    GEOMETRY,
)
from .ai_translations import (
    ENVIRONMENT,
    MODELS,
    PROCESSING,
    AI_GEOMETRY,
    PANORAMA,
    UPSCALE,
    BACKGROUND_REMOVAL,
    AI_CUTOUT,
)
from .api import *


TRANSLATIONS = build_translations(
    COMMON,
    CLIPBOARD,
    COLOR,
    FRAME,
    RECTIFY,
    MASK,
    CUTOUT,
    GEOMETRY,
    ENVIRONMENT,
    MODELS,
    PROCESSING,
    AI_GEOMETRY,
    PANORAMA,
    UPSCALE,
    BACKGROUND_REMOVAL,
    AI_CUTOUT,
)

CLASSES = (
    # Settings
    Preferences,
    Settings,

    # Operators
    CreateSeamlessGroup,
    SetSeamlessGroup,
    PasteClipboardImage,
    BakeMesh,
    SetColorRef,
    MatchColorSequence,
    MatchColorRef,
    ToPlane,
    ExtractFrames,
    CleanUnusedSequences,
    ToWorld,
    Cutout,
    CutoutGesture,
    Frame,
    FrameGesture,
    Mask,
    Rectify,
    ToDepthPlane,
    ToReliefPlane,
    CutoutAI,
    GenerateTripoModel,
    ToPanorama,
    SetupAIServer,
    OpenAIEnvironmentSettings,
    DownloadModel,
    UnloadModels,
    RemoveBg,
    Upscale,

    # Menus
    SeamlessGroupMenu,
    ImageMenu,
    ObjectMenu,
    TextureNodeMenu,

    # Panels
    JobsPanel,
    ColorMatchPanel,
    SeamlessGroupsPanel,
    ServerPanel,
    DangerZonePanel,
)

TOOLS = (
    (CutoutTool, {"separator": True}),
    (FrameTool, {"after": {CutoutTool.bl_idname}, "group": True}),
    (MaskTool, {"after": {FrameTool.bl_idname}, "separator": False}),
    (RectifyTool, {"after": {MaskTool.bl_idname}, "separator": False}),
)


def draw_image_context_menu(self, context):
    if not is_image_empty(context.object):
        return
    self.layout.menu(ImageMenu.bl_idname, icon="OUTLINER_OB_IMAGE")
    self.layout.separator()


def draw_image_object_context_menu(self, context):
    obj = context.object
    if is_image_object(obj):
        self.layout.menu(ObjectMenu.bl_idname, icon="OUTLINER_OB_IMAGE")
    elif object_image_texture(obj, context.scene.render.engine) is not None:
        self.layout.menu(TextureNodeMenu.bl_idname, icon="OUTLINER_OB_IMAGE")
    elif getattr(obj, "type", None) in OBJECT_TYPES:
        self.layout.menu(ObjectMenu.bl_idname, icon="OUTLINER_OB_IMAGE")
    else:
        return
    self.layout.separator()


def draw_texture_node_context_menu(self, context):
    if active_texture_node(context) is None:
        return
    self.layout.menu(TextureNodeMenu.bl_idname, icon="OUTLINER_OB_IMAGE")
    self.layout.separator()


MENUS = (
    (bpy.types.VIEW3D_MT_object_context_menu, draw_image_context_menu),
    (bpy.types.VIEW3D_MT_object_context_menu, draw_image_object_context_menu),
    (bpy.types.NODE_MT_context_menu, draw_texture_node_context_menu),
)


def register():
    bpy.app.translations.register(__package__, TRANSLATIONS)
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.anyimage_settings = bpy.props.PointerProperty(
        type=Settings)
    ensure_mutable_object_tools()
    for tool, options in TOOLS:
        bpy.utils.register_tool(tool, **options)
    for menu, draw in MENUS:
        menu.prepend(draw)
    keymaps.register()
    register_color_references()
    subscribe_seamless_names()
    bpy.app.handlers.load_post.append(subscribe_seamless_names)
    bpy.app.handlers.depsgraph_update_post.append(redraw_seamless_groups)
    runtime.register()


def unregister():
    runtime.unregister()
    bpy.app.handlers.depsgraph_update_post.remove(redraw_seamless_groups)
    bpy.app.handlers.load_post.remove(subscribe_seamless_names)
    bpy.msgbus.clear_by_owner(redraw_seamless_groups)
    unregister_color_references()
    keymaps.unregister()
    for menu, draw in reversed(MENUS):
        menu.remove(draw)
    ensure_mutable_object_tools()
    for tool, _options in reversed(TOOLS):
        bpy.utils.unregister_tool(tool)
    if hasattr(bpy.types.Scene, "anyimage_settings"):
        del bpy.types.Scene.anyimage_settings
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    bpy.app.translations.unregister(__package__)
