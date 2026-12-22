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
from ..common.conversion import create_plane_object, validate_conversion
from ..common.image_target import push_edit_undo
from ..common.jobs import submit_failed
from ..common.viewport import apply_material_preview


def convert_plane(view_layer, owner, image, size, timing=None, scene_frame=None):
    material = None
    try:
        material = create_image_material(image, material_name=image_base_name(owner.data), timing=timing,
                                         scene_frame=scene_frame)
        return create_plane_object(view_layer, owner, material, image_empty_bounds(owner, size))
    except BaseException:
        if material is not None and material.users == 0:
            bpy.data.materials.remove(material, do_unlink=True)
        bpy.data.images.remove(image, do_unlink=True)
        raise


def to_plane(source, *, on_done=None):
    """Return a Job replacing an Image Empty with a plane, preserving sequence playback."""
    context = bpy.context
    try:
        scene, view_layer = context.scene, context.view_layer
        compensation = color_compensation(scene)
    except Exception as error:
        return submit_failed(error, on_done)
    steps = _to_plane_job(scene, view_layer, source, compensation, push_undo=True)
    return runtime.submit(steps, on_done=on_done)


def _to_plane_job(scene, view_layer, owner, compensation, *, push_undo=False):
    validate_conversion(scene, view_layer, owner)
    original = owner.data
    if not is_animated_image(original):
        image = create_material_color_image(original, compensation=compensation, linear=True)
        obj = convert_plane(view_layer, owner, image, original.size)
    else:
        source = sequence_source(original, owner)
        count = source["count"]
        label = bpy.app.translations.pgettext_iface("Converting to Plane")
        with sequence_output(source, "plane", extension="exr") as paths:
            for index, rgba in enumerate(sequence_pixels(source)):
                write_material_color(paths[index], source["format"], rgba, compensation)
                yield (index + 1) / count, f"{label} {index + 1}/{count}"
            validate_conversion(scene, view_layer, owner)
            timing = result_playback(owner, source)
            image = load_material_color(paths[0], source["name"], source["format"], sequence=True)
            obj = convert_plane(view_layer, owner, image, source["size"], timing, scene.frame_current)
    apply_material_preview(view_layer)
    if push_undo:
        push_edit_undo(ToPlane.bl_label)
    return obj


class ToPlane(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.to_plane"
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

    def bind(self, context):
        self._source = context.object
        self._scene = context.scene
        self._view_layer = context.view_layer
        self._compensation = color_compensation(context.scene)

    def run(self):
        yield from _to_plane_job(self._scene, self._view_layer, self._source, self._compensation)
