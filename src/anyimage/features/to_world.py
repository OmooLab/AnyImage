"""Convert the current Image Empty frame into the scene World."""

import bpy

from ..common.color_image import color_compensation, material_color_image
from ..common.animation import current_frame
from ..common.conversion import validate_conversion
from ..common.image import image_size, image_rgba, is_image_empty
from ..common.image_target import push_edit_undo
from ..common.panorama import create_panorama_world, panorama_crop_bounds, panorama_crop_warning
from ..common.viewport import configure_viewport_shading


def to_world(source):
    """Replace an Image Empty with the scene World from its centered 2:1 crop and return the World."""
    context = bpy.context
    scene = context.scene
    validate_conversion(scene, context.view_layer, source)
    with current_frame(source, scene.frame_current) as image:
        bounds = panorama_crop_bounds(*image.size)
        world = _to_world(scene, source, image, bounds)
    push_edit_undo(ToWorld.bl_label)
    return world


def _to_world(scene, source, image, bounds):
    with material_color_image(
        image, bounds=bounds, rgba=image_rgba(image), compensation=color_compensation(scene),
    ) as color:
        previous_world = scene.world
        world = create_panorama_world(source.data, color)
        try:
            scene.world = world
            bpy.data.objects.remove(source, do_unlink=True)
        except Exception:
            scene.world = previous_world
            bpy.data.worlds.remove(world)
            raise
    return world


class ToWorld(bpy.types.Operator):
    bl_idname = "anyimage.to_world"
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
        scene, source = context.scene, context.object
        try:
            validate_conversion(scene, context.view_layer, source)
            with current_frame(source, scene.frame_current) as image:
                bounds = panorama_crop_bounds(*image.size)
                if warning := panorama_crop_warning(image.size, bounds):
                    self.report({"WARNING"}, warning)
                _to_world(scene, source, image, bounds)
        except ValueError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        configure_viewport_shading(context.view_layer, context.area, use_scene_world=True)
        return {"FINISHED"}
