import bpy

from .. import JobOperator
from ..common.animation import animation_needs_save, animation_source, extract_frames
from ..common.image import is_image_empty, owner_image
from ..common.image_target import ImageEditTarget, image_edit_owner


class ExtractFrames(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.extract_frames"
    bl_label = "Extract Frames"
    bl_description = "Save the playback range as a PNG sequence and use it on this Image Empty"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        owner = image_edit_owner(context)
        if is_image_empty(owner) and context.mode != "OBJECT":
            return False
        image = owner_image(owner)
        return image is not None and image.source == "MOVIE"

    def invoke(self, context, event):
        if animation_needs_save(self, owner_image(image_edit_owner(context))):
            return {"CANCELLED"}
        return self.execute(context)

    def run(self, context):
        target = ImageEditTarget.bind(context)
        source = animation_source(target.image, target.owner)
        yield from extract_frames(target, source)
