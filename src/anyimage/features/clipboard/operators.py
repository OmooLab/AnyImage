import bpy

from .actions import (
    IMAGE_NODE_TYPES,
    clipboard_source,
    paste_image,
    paste_in_editor,
    paste_movie,
    paste_location,
    replacement_for_brush,
    replacement_for_context,
    replacement_for_owner,
    replace_pasted_image,
    target_for_context,
)
from ...common.image import MOVIE_EXTENSIONS, is_image_empty
from ...common.image_target import prepare_image_undo, push_edit_undo
from ...common.viewport import redraw_area
from ...preferences import addon_preferences
from .brush import active_brush, set_brush_preview
from .clipboard import (
    ClipboardImageUnavailable,
    clipboard_image_supported,
    read_clipboard_file,
    read_clipboard_image,
)


def _clipboard_movie():
    path = read_clipboard_file()
    return path if path and path.suffix.lower() in MOVIE_EXTENSIONS else None


def paste_clipboard_image(target=None, *, location=None):
    """Paste from the clipboard and return the created or edited owner.

    Omit the target to create an Image Empty, including for a movie file.
    A node tree or World creates a new node. An image node, Image Empty
    or active paint brush receives the pasted image directly.
    """
    context = bpy.context
    movie = _clipboard_movie() if target is None else None
    if movie:
        result = paste_movie(context, movie, location)
    else:
        replacement = _paste_replacement(context, target, location)
        data, suffix = read_clipboard_image()
        if replacement is not None:
            prepare_image_undo(replacement.image)
        with clipboard_source(data, suffix) as image:
            if replacement is not None:
                replace_pasted_image(replacement, image, context.scene)
                result = target
            else:
                result = paste_image(context, image, target, location)
    push_edit_undo(PasteClipboardImage.bl_label)
    return result


def _paste_replacement(context, target, location):
    if target is None or isinstance(target, (bpy.types.NodeTree, bpy.types.World)):
        return None
    if location is not None:
        raise ValueError("Location only applies when creating an Empty or node")
    if isinstance(target, bpy.types.Brush):
        if target != active_brush(context):
            raise ValueError("Expected the active paint brush")
        return replacement_for_brush(target)
    if not is_image_empty(target) and not (isinstance(target, bpy.types.Node) and target.bl_idname in IMAGE_NODE_TYPES):
        raise ValueError("Expected an Image Empty, image node, node tree, World or active paint brush")
    replacement = replacement_for_owner(target)
    if replacement is None:
        raise ValueError("Expected an existing image without a linked input")
    return replacement


def show_reference_overlays(context):
    space = context.space_data
    if space and space.type == "VIEW_3D" and getattr(addon_preferences(context), "auto_material_preview", True):
        space.overlay.show_overlays = True
        space.overlay.show_extras = True


class PasteClipboardImage(bpy.types.Operator):
    bl_idname = "anyimage.paste_clipboard_image"
    bl_label = "Paste Clipboard Image"
    bl_description = "Paste an image or reference a video from the clipboard"
    bl_options = {"REGISTER", "UNDO"}

    location: bpy.props.FloatVectorProperty(
        size=3,
        options={"HIDDEN", "SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        return clipboard_image_supported() and target_for_context(context) is not None

    def invoke(self, context, event):
        location = paste_location(context, event)
        if location is not None:
            values = tuple(location)
            self.location = (*values, 0.0)[:3]
        return self.execute(context)

    def execute(self, context):
        try:
            target = target_for_context(context)
            movie = _clipboard_movie() if target == "IMAGE_EMPTY" else None
            if movie:
                location = self.location if self.properties.is_property_set("location") else None
                paste_movie(context, movie, location)
                show_reference_overlays(context)
                self.report({"INFO"}, bpy.app.translations.pgettext_rpt(
                    "Video linked to original file: {path}").format(path=movie))
                redraw_area(context)
                return {"FINISHED"}
            image_data, suffix = read_clipboard_image()
            replacement = replacement_for_context(context)
            with clipboard_source(image_data, suffix) as image:
                if replacement is not None:
                    pasted = replace_pasted_image(replacement, image, context.scene)
                else:
                    location = self.location if self.properties.is_property_set("location") else None
                    pasted = paste_in_editor(context, image, location)
        except ClipboardImageUnavailable:
            return {"PASS_THROUGH"}
        except (OSError, RuntimeError, ValueError, TypeError) as error:
            self.report({"ERROR"}, bpy.app.translations.pgettext_rpt(
                "Unable to paste clipboard image: {error}"
            ).format(error=bpy.app.translations.pgettext_rpt(str(error))))
            return {"CANCELLED"}

        redraw_area(context)
        if target == "IMAGE_EMPTY" and replacement is None:
            show_reference_overlays(context)
        if getattr(context, "mode", None) == "PAINT_TEXTURE" and target == "TOOL_TEXTURE":
            try:
                set_brush_preview(context, active_brush(context), pasted)
            except (RuntimeError, OSError, ValueError) as error:
                self.report({"WARNING"}, str(error))
                return {"FINISHED"}

        self.report({"INFO"}, bpy.app.translations.pgettext_rpt(
            "Replaced and packed {name}" if replacement is not None else "Pasted and packed {name}"
        ).format(name=pasted.name))
        return {"FINISHED"}
