from pathlib import Path

import bpy

DEFAULT_ROOT = Path.home() / ".anyimage"

DEFAULT_MAX_FRAME_RESOLUTION = 2048
MIN_FRAME_RESOLUTION = 64
MAX_FRAME_RESOLUTION = 8192
DEFAULT_CUTOUT_BOUNDARY_PADDING = 2.0
MIN_CUTOUT_BOUNDARY_PADDING = 1.0
MAX_CUTOUT_BOUNDARY_PADDING = 4.0
ADDON_PACKAGE = __package__
BALLOON_PROFILE_ALGORITHM_ITEMS = (
    (
        "POISSON",
        "Poisson",
        "Create a smooth, rounded bulge within the Cutout outline.",
    ),
    ("TEDDY", "Teddy", "Create a bulge shaped by the Cutout's central branches."),
)


def addon_preferences(context=None):
    preference_context = (
        context if getattr(context, "preferences", None) is not None else bpy.context
    )
    addon = preference_context.preferences.addons.get(ADDON_PACKAGE)
    return getattr(addon, "preferences", None)


def configured_use_mirror(context=None):
    return getattr(addon_preferences(context), "use_mirror", False)


def server_location(path=None):
    """Read the Server location or persist a new one in Blender preferences."""
    preferences = addon_preferences()
    if path is not None:
        previous = preferences.storage_root
        preferences.storage_root = str(path)
        try:
            if "FINISHED" not in bpy.ops.wm.save_userpref():
                raise RuntimeError("Unable to save the Server location")
        except Exception:
            preferences.storage_root = previous
            raise
    configured = getattr(preferences, "storage_root", "")
    return Path(bpy.path.abspath(configured)) if configured else DEFAULT_ROOT


def configured_min_cutout_relative_edge_length(context=None):
    percent = float(getattr(addon_preferences(context), "min_cutout_relative_edge_length", 1.0))
    return min(max(percent, 0.001), 100.0) / 100.0


def configured_cutout_boundary_padding(context=None):
    value = float(
        getattr(
            addon_preferences(context),
            "cutout_boundary_padding",
            DEFAULT_CUTOUT_BOUNDARY_PADDING,
        )
    )
    return min(max(value, MIN_CUTOUT_BOUNDARY_PADDING), MAX_CUTOUT_BOUNDARY_PADDING)


def configured_max_frame_resolution(context=None):
    preferences = addon_preferences(context)
    value = int(
        getattr(
            preferences,
            "max_frame_resolution",
            DEFAULT_MAX_FRAME_RESOLUTION,
        )
    )
    return min(max(value, MIN_FRAME_RESOLUTION), MAX_FRAME_RESOLUTION)


class PreferencesLite(bpy.types.AddonPreferences):
    bl_idname = ADDON_PACKAGE

    color_compensation: bpy.props.FloatProperty(
        name="Color Compensation",
        description="Blend from sRGB to full inverse view transform when creating color textures",
        default=0.3,
        min=0.0,
        max=1.0,
        subtype="FACTOR",
    )

    auto_material_preview: bpy.props.BoolProperty(
        name="Automatic Viewport Setup",
        description="Adjust overlays, material preview and scene world lighting for each operation",
        default=True,
    )

    min_cutout_relative_edge_length: bpy.props.FloatProperty(
        name="Minimum Relative Edge Length",
        description="Minimum target edge length as a percentage of the Cutout bounds' longest side",
        default=1.0,
        min=0.001,
        max=100.0,
        soft_min=0.5,
        soft_max=10.0,
        subtype="PERCENTAGE",
    )

    cutout_boundary_padding: bpy.props.FloatProperty(
        name="Boundary Padding",
        description="Sample inward and extend Cutout image data at the outline",
        default=DEFAULT_CUTOUT_BOUNDARY_PADDING,
        min=MIN_CUTOUT_BOUNDARY_PADDING,
        max=MAX_CUTOUT_BOUNDARY_PADDING,
        subtype="PIXEL",
    )

    max_frame_resolution: bpy.props.IntProperty(
        name="Maximum Frame Resolution",
        description="Set the maximum length, in pixels, of the combined image's longest edge.",
        default=DEFAULT_MAX_FRAME_RESOLUTION,
        min=MIN_FRAME_RESOLUTION,
        max=MAX_FRAME_RESOLUTION,
        step=128,
        subtype="PIXEL",
    )

    balloon_profile_algorithm: bpy.props.EnumProperty(
        name="Balloon Profile",
        description="Control how the Cutout surface bulges outward from its outline.",
        items=BALLOON_PROFILE_ALGORITHM_ITEMS,
        default="POISSON",
    )

    @staticmethod
    def _draw_box(layout, label):
        box = layout.box()
        box.label(text=label, text_ctxt="AnyImage")
        return box

    def draw(self, _context):
        layout = self.layout
        tools = self._draw_box(layout, "Tools")
        tools.prop(self, "auto_material_preview")
        tools.prop(self, "color_compensation", slider=True)
        tools.separator(type="LINE")
        tools.label(text="Frame Images", text_ctxt="AnyImage")
        tools.prop(self, "max_frame_resolution")
        tools.separator(type="LINE")
        self._draw_cutout(tools)

    def _draw_cutout(self, tools):
        tools.label(text="Cutout", text_ctxt="AnyImage")
        tools.prop(self, "min_cutout_relative_edge_length")
        tools.prop(self, "cutout_boundary_padding")
        tools.prop(self, "balloon_profile_algorithm")
