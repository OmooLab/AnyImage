"""Convert the current Image Empty frame into the scene World."""

import bpy

from ..common.color_image import material_color_image
from ..common.animation import current_frame
from ..common.image import image_size, image_rgba, is_image_empty
from ..common.panorama import create_panorama_world, panorama_crop_bounds, report_panorama_crop
from ..common.viewport import apply_material_preview


class ConvertToWorld(bpy.types.Operator):
    bl_idname = "anyimage.convert_to_world"
    bl_label = "Convert to World"
    bl_description = "Use the Image Empty as the scene environment"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.object
        try:
            return is_image_empty(obj) and image_size(obj.data)[0] >= 2
        except ValueError:
            return False

    def execute(self, context):
        source = context.object
        try:
            with current_frame(source) as image:
                bounds = panorama_crop_bounds(*image.size)
                report_panorama_crop(self, image.size, bounds)
                rgba = image_rgba(image)
                with material_color_image(image, bounds=bounds, rgba=rgba) as color:
                    previous_world = context.scene.world
                    world = create_panorama_world(source.data, color)
                    try:
                        context.scene.world = world
                        bpy.data.objects.remove(source, do_unlink=True)
                    except Exception:
                        context.scene.world = previous_world
                        bpy.data.worlds.remove(world)
                        raise
        except ValueError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        apply_material_preview(context, use_scene_world=True)
        return {"FINISHED"}
