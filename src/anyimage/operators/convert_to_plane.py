import bpy

from .. import JobOperator
from ..common.animation import (
    result_playback, sequence_input_ready, sequence_output, sequence_pixels, sequence_source,
)
from ..common.image import image_base_name, image_empty_bounds, is_animated_image, is_image_empty
from ..common.material import create_image_material
from ..common.color_image import create_material_color_image, load_material_color, write_material_color
from ..common.conversion import create_plane_object
from ..common.viewport import apply_material_preview


def convert_plane(context, owner, image, size, timing=None):
    material = None
    try:
        material = create_image_material(image, material_name=image_base_name(owner.data), timing=timing)
        create_plane_object(context, owner, material, image_empty_bounds(owner, size))
    except BaseException:
        if material is not None and material.users == 0:
            bpy.data.materials.remove(material, do_unlink=True)
        bpy.data.images.remove(image, do_unlink=True)
        raise


class ConvertToPlane(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.convert_to_plane"
    bl_label = "Convert to Plane"
    bl_description = "Convert the complete Image Empty into a rectangular plane"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return is_image_empty(context.object)

    def invoke(self, context, event):
        owner = context.object
        if not sequence_input_ready(self, owner.data):
            return {"CANCELLED"}
        return self.execute(context)

    def run(self, context):
        owner = context.object
        if not is_animated_image(owner.data):
            image = create_material_color_image(owner.data, linear=True)
            convert_plane(context, owner, image, owner.data.size)
            apply_material_preview(context)
            return
        original = owner.data
        source = sequence_source(original, owner)
        count = source["count"]
        label = bpy.app.translations.pgettext_iface("Converting to Plane")
        with sequence_output(source, "plane", extension="exr") as paths:
            for index, rgba in enumerate(sequence_pixels(source)):
                write_material_color(paths[index], source["format"], rgba)
                yield (index + 1) / count, f"{label} {index + 1}/{count}"
            if not is_image_empty(owner) or owner.data != original or owner.name not in context.scene.objects:
                raise ValueError("The conversion source image has changed")
            timing = result_playback(owner, source)
            image = load_material_color(paths[0], source["name"], source["format"], sequence=True)
            convert_plane(context, owner, image, source["size"], timing)
        apply_material_preview(context)
