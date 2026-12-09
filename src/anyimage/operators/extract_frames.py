import bpy

from ..common.animation import (
    animation_needs_save, animation_source, commit_sequence, movie_frames,
    publish_sequence, result_playback, sequence_output,
)
from ..common.frame_progress import FrameProgress
from ..common.image import byte_pixels, is_image_empty, owner_image
from ..common.image_target import ImageEditTarget, image_edit_owner


def extract_frames(target, source, after_extract="NONE"):
    from PIL import Image

    with sequence_output(source, extension="png") as (directory, paths):
        for index, rgba in enumerate(movie_frames(source)):
            Image.fromarray(byte_pixels(rgba)).save(paths[index], compress_level=1)
            yield
        target.validate_binding()
        timing = result_playback(target.owner, source)
        with publish_sequence(directory, paths) as first:
            commit_sequence(target, first, timing)

    if after_extract == "NONE":
        return
    # The nested operator must bind the original owner, even in a different editor.
    with bpy.context.temp_override(anyimage_edit_owner=target.owner, anyimage_edit_object=target.object_owner):
        if after_extract == "remove_background":
            bpy.ops.anyimage.remove_image_background()
        elif after_extract == "upscale_image":
            bpy.ops.anyimage.upscale_image()


class ExtractFrames(bpy.types.Operator):
    bl_idname = "anyimage.extract_frames"
    bl_label = "Extract Frames"
    bl_description = "Save the playback range as a PNG sequence and use it on this Image Empty"
    bl_options = {"REGISTER", "UNDO"}

    after_extract: bpy.props.EnumProperty(
        items=[("NONE", "None", ""), ("remove_background", "Remove Background", ""),
               ("upscale_image", "Upscale", "")],
        default="NONE", options={"HIDDEN", "SKIP_SAVE"},
    )
    _progress = None

    @classmethod
    def poll(cls, context):
        owner = image_edit_owner(context)
        if is_image_empty(owner) and context.mode != "OBJECT":
            return False
        image = owner_image(owner)
        return image is not None and image.source == "MOVIE"

    def execute(self, context):
        try:
            target = ImageEditTarget.bind(context)
            if animation_needs_save(self, target.image):
                return {"CANCELLED"}
            source = animation_source(target.image, target.owner)
            frames = extract_frames(target, source, self.after_extract)
            return FrameProgress(frames, source["count"], "Extracting Frames").start(self, context)
        except (ValueError, RuntimeError, OSError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

    def modal(self, context, event):
        return self._progress.modal(self, event)

    def cancel(self, context):
        if self._progress is not None:
            self._progress.close()
            self._progress = None
