"""Extract video frames and manage generated image sequences."""

import re
from pathlib import Path

import bpy

from ..runtime import JobOperator, runtime
from ..common.animation import animation_source, movie_frames, save_frames, sequence_input_ready
from ..common.image import is_image_empty, owner_image
from ..common.image_target import ImageEditTarget, image_edit_owner, push_edit_undo
from ..common.jobs import submit_failed


def extract_frames(target, *, on_done=None):
    """Return a Job replacing a movie with a PNG sequence on the submitted object or node."""
    try:
        binding = ImageEditTarget.from_source(target, bpy.context.scene)
    except Exception as error:
        return submit_failed(error, on_done)
    return runtime.submit(_extract_frames(binding, prepare_undo=True), on_done=on_done)


def _extract_frames(target, *, prepare_undo=False):
    image = target.image
    if image.source != "MOVIE":
        raise ValueError("Expected a video")
    clip = animation_source(image, target.owner)
    yield from save_frames(target, clip, movie_frames(clip), progress_label="Extracting Frames")
    if prepare_undo:
        push_edit_undo(ExtractFrames.bl_label)
    return target.source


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

    def bind(self, context):
        self._target = ImageEditTarget.bind(context)

    def run(self):
        yield from _extract_frames(self._target)
        return "Video frames extracted"


def unused_sequences():
    """Find sequence folders under //AnyImage/ not referenced by the open blend file."""
    if not bpy.data.is_saved:
        return {}
    root = Path(bpy.data.filepath).with_name("AnyImage")
    if not root.is_dir() or root.resolve() != root:
        return {}
    used = {Path(path).parent.resolve() for path in bpy.utils.blend_paths(absolute=True) if path}
    unused = {}
    for directory in root.iterdir():
        if directory in used or not directory.is_dir() or directory.resolve() != directory:
            continue
        files = list(directory.iterdir())
        if not files or files == [directory / ".anyimage"]:
            continue
        if all(
            (path.name == ".anyimage" or re.fullmatch(r"frame\.[0-9]{4,}\.(png|exr)", path.name))
            and path.is_file() and not path.is_symlink() for path in files
        ):
            unused[directory] = {path: path.stat().st_size for path in files}
    return unused


def clean_unused_sequences(preview):
    """Recheck the unused_sequences() snapshot, delete its directories and return the count."""
    current = unused_sequences()
    if current != preview:
        raise ValueError("Sequence usage changed. Please review again.")
    for directory, files in current.items():
        for path in files:
            path.unlink()
        directory.rmdir()
    return len(current)


class CleanUnusedSequences(bpy.types.Operator):
    bl_idname = "anyimage.clean_unused_sequences"
    bl_label = "Clean Unused Sequences"
    bl_description = "Delete sequences in //AnyImage/ not used by the current blend file"

    @classmethod
    def poll(cls, context):
        return bpy.data.is_saved

    def invoke(self, context, event):
        try:
            self._unused = unused_sequences()
        except OSError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if not self._unused:
            self.report({"INFO"}, "No unused sequences in //AnyImage/")
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self, width=460, confirm_text="Delete")

    def draw(self, context):
        layout = self.layout
        label = bpy.app.translations.pgettext_iface
        size = sum(sum(files.values()) for files in self._unused.values()) / 1_000_000
        layout.label(text=label("Unused sequences: {count} ({size:.2f} MB)").format(
            count=len(self._unused), size=size), icon="TRASH")
        layout.label(text="//AnyImage/", translate=False)
        layout.label(text="Undo history, other projects or backups may need these files.")
        layout.label(text="Deletion cannot be undone.", icon="ERROR")

    def execute(self, context):
        if not getattr(self, "_unused", None):
            return {"CANCELLED"}
        try:
            clean_unused_sequences(self._unused)
        except ValueError as error:
            self.report({"WARNING"}, str(error))
            return {"CANCELLED"}
        except OSError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}
