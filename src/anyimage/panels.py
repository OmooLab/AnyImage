import bpy

from .runtime import runtime
from .features.color_match.reference import get_color_reference
from .common.image import is_static_image
from .features.sequences import CleanUnusedSequences
from .features.seamless import seamless_groups


class JobsPanel(bpy.types.Panel):
    bl_label = "Jobs"
    bl_idname = "ANYIMAGE_PT_jobs"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Any Image"
    bl_order = 0

    @classmethod
    def poll(cls, _context):
        return bool(runtime.jobs)

    def draw(self, _context):
        runtime.draw_jobs(self.layout)


class DangerZonePanelLite(bpy.types.Panel):
    bl_label = "Danger Zone"
    bl_idname = "ANYIMAGE_PT_danger_zone"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Any Image"
    bl_order = 100
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, _context):
        self.layout.operator_context = "INVOKE_DEFAULT"
        self.layout.operator(CleanUnusedSequences.bl_idname, icon="TRASH")


class ColorMatchPanel(bpy.types.Panel):
    bl_label = "Color Match"
    bl_idname = "ANYIMAGE_PT_color_match"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Any Image"
    bl_order = 10

    def draw(self, context):
        image = context.scene.anyimage_settings.color_reference
        if not is_static_image(image):
            self.layout.label(text="No color reference")
            return
        self.layout.label(text=image.name, translate=False)
        try:
            reference = get_color_reference(image)
        except (RuntimeError, ValueError):
            return
        self.layout.template_icon(icon_value=reference.icon_id, scale=6.0)
        if reference.transfer is not None:
            row = self.layout.row(align=True)
            weights = reference.transfer.weights ** 0.5
            total = weights.sum()
            for index, weight in enumerate(weights):
                cell = row.row(align=True)
                cell.scale_x = max(weight / total * len(weights), 0.1)
                cell.prop(context.scene.anyimage_settings, f"reference_swatch_{index}", text="")


def redraw_seamless_groups(scene=None, depsgraph=None):
    if depsgraph and not depsgraph.id_type_updated("NODETREE"):
        return
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D" and area.spaces.active.show_region_ui:
                for region in area.regions:
                    if region.type == "UI":
                        region.tag_redraw()


def subscribe_seamless_names(_file=None):
    for prop in ("name", "label"):
        bpy.msgbus.subscribe_rna(
            key=(bpy.types.Node, prop), owner=redraw_seamless_groups,
            args=(), notify=redraw_seamless_groups,
        )


subscribe_seamless_names._bpy_persistent = True
redraw_seamless_groups._bpy_persistent = True


class SeamlessGroupsPanel(bpy.types.Panel):
    bl_label = "Seamless Groups"
    bl_idname = "ANYIMAGE_PT_seamless_groups"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Any Image"
    bl_order = 20

    def draw(self, context):
        groups = seamless_groups(context.scene)
        if not groups:
            self.layout.label(text="No Seamless Groups")
        for _, label in groups:
            self.layout.label(text=label, translate=False)
