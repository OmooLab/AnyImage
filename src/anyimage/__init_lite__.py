"""Register and unregister the Lite edition."""

import bpy
from blendjob import JobRuntime

runtime = JobRuntime("anyimage")
JobOperator = runtime.JobOperator

from . import keymaps
from .preferences import PreferencesLite
from .properties import SettingsLite
from .common.color_reference import register_color_references, unregister_color_references

from .operators.clipboard_image import PasteClipboardImage
from .operators.bake_mesh import BakeMesh
from .operators.color_match import MatchColorReference, MatchColorSequence, SetColorReference
from .operators.convert_to_plane import ConvertToPlane
from .operators.extract_frames import ExtractFrames
from .operators.clean_sequences import CleanUnusedSequences
from .common.animation import start_sequence_session
from .operators.convert_to_world import ConvertToWorld
from .operators.cutout_tool import CreateCutoutShape, SelectCutoutSelection
from .operators.frame_tool import CompositeFrame, FrameImages
from .operators.mask_tool import EditImageAlpha
from .operators.rectify_tool import RectifyImagePerspective

from .menus import ImageMenuLite, ObjectMenuLite, TextureNodeMenuLite, SeamlessGroupMenu
from .operators.seamless import OBJECT_TYPES, CreateSeamlessGroup, SetSeamlessGroup
from .panels import (
    ColorMatchPanel, DangerZonePanelLite, JobsPanel, SeamlessGroupsPanel,
    redraw_seamless_groups, subscribe_seamless_names,
)
from .common.image import is_image_empty
from .common.image_target import is_image_object, active_texture_node, object_image_texture
from .tools import CutoutTool, FrameTool, MaskTool, RectifyTool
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


TRANSLATIONS = build_translations(
    COMMON,
    CLIPBOARD,
    COLOR,
    FRAME,
    RECTIFY,
    MASK,
    CUTOUT,
    GEOMETRY,
)

CLASSES = (
    # Settings
    PreferencesLite,
    SettingsLite,

    # Operators
    CreateSeamlessGroup,
    SetSeamlessGroup,
    PasteClipboardImage,
    BakeMesh,
    SetColorReference,
    MatchColorSequence,
    MatchColorReference,
    ConvertToPlane,
    ExtractFrames,
    CleanUnusedSequences,
    ConvertToWorld,
    CreateCutoutShape,
    SelectCutoutSelection,
    CompositeFrame,
    FrameImages,
    EditImageAlpha,
    RectifyImagePerspective,

    # Menus
    SeamlessGroupMenu,
    ImageMenuLite,
    ObjectMenuLite,
    TextureNodeMenuLite,

    # Panels
    JobsPanel,
    ColorMatchPanel,
    SeamlessGroupsPanel,
    DangerZonePanelLite,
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
    self.layout.menu(ImageMenuLite.bl_idname, icon="OUTLINER_OB_IMAGE")
    self.layout.separator()


def draw_image_object_context_menu(self, context):
    obj = context.object
    if is_image_object(obj):
        self.layout.menu(ObjectMenuLite.bl_idname, icon="OUTLINER_OB_IMAGE")
    elif object_image_texture(obj) is not None:
        self.layout.menu(TextureNodeMenuLite.bl_idname, icon="OUTLINER_OB_IMAGE")
    elif getattr(obj, "type", None) in OBJECT_TYPES:
        self.layout.menu(ObjectMenuLite.bl_idname, icon="OUTLINER_OB_IMAGE")
    else:
        return
    self.layout.separator()


def draw_texture_node_context_menu(self, context):
    if active_texture_node(context) is None:
        return
    self.layout.menu(TextureNodeMenuLite.bl_idname, icon="OUTLINER_OB_IMAGE")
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
    bpy.types.Scene.anyimage_settings = bpy.props.PointerProperty(type=SettingsLite)
    for tool, options in TOOLS:
        bpy.utils.register_tool(tool, **options)
    for menu, draw in MENUS:
        menu.prepend(draw)
    keymaps.register()
    register_color_references()
    subscribe_seamless_names()
    bpy.app.handlers.load_post.append(start_sequence_session)
    bpy.app.handlers.load_post.append(subscribe_seamless_names)
    bpy.app.handlers.depsgraph_update_post.append(redraw_seamless_groups)
    runtime.register()


def unregister():
    runtime.unregister()
    bpy.app.handlers.depsgraph_update_post.remove(redraw_seamless_groups)
    bpy.app.handlers.load_post.remove(subscribe_seamless_names)
    bpy.app.handlers.load_post.remove(start_sequence_session)
    bpy.msgbus.clear_by_owner(redraw_seamless_groups)
    unregister_color_references()
    keymaps.unregister()
    for menu, draw in reversed(MENUS):
        menu.remove(draw)
    for tool, _options in reversed(TOOLS):
        bpy.utils.unregister_tool(tool)
    if hasattr(bpy.types.Scene, "anyimage_settings"):
        del bpy.types.Scene.anyimage_settings
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    bpy.app.translations.unregister(__package__)
