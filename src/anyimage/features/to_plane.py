import bpy

from ..runtime import JobOperator, runtime
from ..common.animation import (
    result_playback, sequence_input_ready, sequence_output, sequence_pixels, sequence_source,
)
from ..common.image import image_base_name, image_empty_bounds, is_animated_image, is_image_empty
from ..common.material import create_image_material
from ..common.color_image import (
    color_compensation, create_material_color_image, load_material_color, write_material_color,
)
from ..common.conversion import conversion_source, create_plane_object, validate_conversion
from ..common.image_target import push_edit_undo
from ..common.viewport import apply_material_preview


def convert_plane(context, owner, image, size, timing=None):
    material = None
    try:
        material = create_image_material(image, material_name=image_base_name(owner.data), timing=timing)
        return create_plane_object(context, owner, material, image_empty_bounds(owner, size))
    except BaseException:
        if material is not None and material.users == 0:
            bpy.data.materials.remove(material, do_unlink=True)
        bpy.data.images.remove(image, do_unlink=True)
        raise


def convert_to_plane(source, *, on_done=None):
    """Return a Job replacing an Image Empty with a plane, preserving sequence playback."""
    return runtime.submit(_convert_to_plane_job(source), on_done=on_done)


def _convert_to_plane_job(source):
    obj = yield from _convert_to_plane(bpy.context, source)
    push_edit_undo(ConvertToPlane.bl_label)
    return obj


def _convert_to_plane(context, owner):
    validate_conversion(context, owner)
    original = owner.data
    if not is_animated_image(original):
        image = create_material_color_image(original, linear=True)
        obj = convert_plane(context, owner, image, original.size)
    else:
        source = sequence_source(original, owner)
        scene = context.scene
        compensation = color_compensation(scene)
        count = source["count"]
        label = bpy.app.translations.pgettext_iface("Converting to Plane")
        with sequence_output(source, "plane", extension="exr") as paths:
            for index, rgba in enumerate(sequence_pixels(source)):
                write_material_color(paths[index], source["format"], rgba, compensation)
                yield (index + 1) / count, f"{label} {index + 1}/{count}"
            conversion_source(owner, original, scene)
            timing = result_playback(owner, source)
            image = load_material_color(paths[0], source["name"], source["format"], sequence=True)
            obj = convert_plane(context, owner, image, source["size"], timing)
    apply_material_preview(context)
    return obj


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
        yield from _convert_to_plane(context, context.object)
