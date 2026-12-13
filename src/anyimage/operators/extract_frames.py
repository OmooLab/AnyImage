import bpy

from .. import JobOperator
from ..common.animation import animation_needs_save, animation_source, movie_frames, save_frames
from ..common.image import is_image_empty, owner_image
from ..common.image_target import ImageEditTarget, image_edit_owner


class ExtractFrames(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.extract_frames"
    bl_label = "Extract Frames"
    bl_description = "Replace the video with a PNG sequence of its playback range"
    bl_options = {"REGISTER", "UNDO"}
    tool_label: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    selected_movies: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})
    _targets = None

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
        if not self.tool_label:
            return self.execute(context)
        if self.selected_movies:
            self._targets = [ImageEditTarget(obj, obj.data) for obj in context.selected_objects
                             if is_image_empty(obj) and obj.data.source == "MOVIE"]
        else:
            self._targets = [ImageEditTarget.bind(context)]
        return context.window_manager.invoke_confirm(
            self, event, title=self.tool_label, icon="NONE",
            message="Extract frames, then run the tool again.",
            confirm_text="Extract Frames",
        )

    def run(self, context):
        targets = self._targets if self._targets is not None else [ImageEditTarget.bind(context)]
        for target in targets:
            target.validate_binding()
            if target.image.source != "MOVIE":
                raise ValueError("Expected a video")
            source = animation_source(target.image, target.owner)
            yield from save_frames(target, source, movie_frames(source), progress_label="Extracting Frames")
        return "Video frames extracted"
