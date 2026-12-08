import bpy

from ..common.animation import (
    animation_needs_save, animation_source, commit_sequence, movie_frames,
    result_playback, sequence_output, sequence_path,
)
from ..common.frame_progress import FrameProgress
from ..common.image import byte_pixels, is_image_empty, owner_image
from ..common.image_target import ImageEditTarget, image_edit_owner


def extract_frames(context, target, source, after_extract="NONE"):
    from PIL import Image

    project = bpy.data.filepath
    with sequence_output(source, extension="png") as directory:
        for index, rgba in enumerate(movie_frames(source)):
            path = sequence_path(directory, source, index, "png")
            Image.fromarray(byte_pixels(rgba)).save(path, compress_level=1)
            yield
        if bpy.data.filepath != project:
            raise RuntimeError("The source media or playback settings changed")
        if (image_edit_owner(context) != target.owner
                or (target.object_owner and context.object != target.object_owner)):
            raise RuntimeError("The source image target is no longer available or has changed")
        target.validate_binding()
        timing = result_playback(target.owner, source)
        commit_sequence(target, sequence_path(directory, source, 0, "png"), timing)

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
            frames = extract_frames(context, target, source, self.after_extract)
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
