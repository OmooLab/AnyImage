import bpy

from ..common.animation import (
    animation_needs_save, animation_source, media_frames, publish_sequence, result_playback, sequence_output,
)
from ..common.frame_progress import FrameProgress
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


def convert_plane_sequence(context, owner, original, source):
    with sequence_output(source, "plane", extension="exr") as (directory, paths):
        for index, rgba in enumerate(media_frames(source)):
            write_material_color(paths[index], source["format"], rgba)
            yield
        if not is_image_empty(owner) or owner.data != original or owner.name not in context.scene.objects:
            raise ValueError("The conversion source image has changed")
        timing = result_playback(owner, source)
        with publish_sequence(directory, paths) as first:
            image = load_material_color(first, source["name"], source["format"], sequence=True)
            convert_plane(context, owner, image, source["size"], timing)
    apply_material_preview(context)


class ConvertToPlane(bpy.types.Operator):
    bl_idname = "anyimage.convert_to_plane"
    bl_label = "Convert to Plane"
    bl_description = "Convert the complete Image Empty into a rectangular plane"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return is_image_empty(context.object)

    _progress = None

    def execute(self, context):
        owner = context.object
        try:
            if animation_needs_save(self, owner.data):
                return {"CANCELLED"}
            if not is_animated_image(owner.data):
                image = create_material_color_image(owner.data, linear=True)
                convert_plane(context, owner, image, owner.data.size)
                apply_material_preview(context)
                return {"FINISHED"}
            source = animation_source(owner.data, owner)
            frames = convert_plane_sequence(context, owner, owner.data, source)
            return FrameProgress(frames, source["count"], "Converting to Plane").start(self, context)
        except (ValueError, OSError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

    def modal(self, context, event):
        return self._progress.modal(self, event)

    def cancel(self, context):
        if self._progress is not None:
            self._progress.close()
            self._progress = None
