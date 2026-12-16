import bpy

from .. import JobOperator
from ..common.animation import animation_source, movie_frames, save_frames, sequence_input_ready
from ..common.image import is_image_empty, owner_image
from ..common.image_target import ImageEditTarget, image_edit_owner


class ExtractFrames(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.extract_frames"
    bl_label = "Extract Frames"
    bl_description = "Replace the video with a PNG sequence of its playback range"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        owner = image_edit_owner(context)
        if is_image_empty(owner) and context.mode != "OBJECT":
            return False
        image = owner_image(owner)
        return image is not None and image.source == "MOVIE"

    def invoke(self, context, event):
        if not sequence_input_ready(self, owner_image(image_edit_owner(context)), extracting=True):
            return {"CANCELLED"}
        return self.execute(context)

    def run(self, context):
        target = ImageEditTarget.bind(context)
        if target.image.source != "MOVIE":
            raise ValueError("Expected a video")
        source = animation_source(target.image, target.owner)
        yield from save_frames(target, source, movie_frames(source), progress_label="Extracting Frames")
        return "Video frames extracted"
