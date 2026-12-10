"""Remove unused sequence outputs from earlier project sessions."""

import re
from pathlib import Path

import bpy

from ..common.animation import SEQUENCE_MARKER, referenced_sequences, sequence_manifest, session_sequences


def unused_sequences():
    """Only consider intact Any Image directories owned by this project."""
    if not bpy.data.is_saved:
        return {}
    project = Path(bpy.data.filepath)
    root = project.with_name("AnyImage")
    if not root.is_dir() or root.resolve() != root:
        return {}
    protected = {path.resolve() for path in session_sequences | referenced_sequences()}
    unused = {}
    for directory in root.iterdir():
        if directory in protected or not directory.is_dir() or directory.resolve() != directory:
            continue
        marker = directory / SEQUENCE_MARKER
        if not marker.is_file() or marker.is_symlink():
            continue
        frames = [path for path in directory.iterdir() if path != marker]
        if not frames or not all(
            re.fullmatch(r"frame\.[0-9]{4,}\.(png|exr)", path.name)
            and path.is_file() and not path.is_symlink() for path in frames
        ):
            continue
        manifest = sequence_manifest(project, frames)
        if marker.stat().st_size == len(manifest) and marker.read_bytes() == manifest:
            unused[directory] = {path: path.stat().st_size for path in frames}
    return unused


class CleanUnusedSequences(bpy.types.Operator):
    bl_idname = "anyimage.clean_unused_sequences"
    bl_label = "Clean Unused Sequences"
    bl_description = "Delete unused Any Image sequences from previous sessions"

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
            self.report({"INFO"}, "No unused sequences from previous sessions")
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self, width=460, confirm_text="Delete")

    def draw(self, context):
        layout = self.layout
        label = bpy.app.translations.pgettext_iface
        size = sum(sum(files.values()) for files in self._unused.values()) / 1_000_000
        layout.label(text=label("Unused sequences: {count} ({size:.2f} MB)").format(
            count=len(self._unused), size=size), icon="TRASH")
        layout.label(text="//AnyImage/", translate=False)
        layout.label(text="Other projects and backups may still use these files.")
        layout.label(text="Deletion cannot be undone.", icon="ERROR")

    def execute(self, context):
        if not getattr(self, "_unused", None):
            return {"CANCELLED"}
        try:
            if unused_sequences() != self._unused:
                self.report({"WARNING"}, "Sequence usage changed. Please review again.")
                return {"CANCELLED"}
            for directory, frames in self._unused.items():
                for path in frames:
                    path.unlink()
                (directory / SEQUENCE_MARKER).unlink()
                directory.rmdir()
        except OSError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}
