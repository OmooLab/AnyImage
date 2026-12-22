import hashlib
import tempfile
from contextlib import contextmanager
from pathlib import Path
from dataclasses import dataclass

import bpy

from ...common.color_image import color_compensation, create_material_color_image
from ...common.image import (
    CLIPBOARD_HASH_PROPERTY,
    assign_owner_image,
    image_content_state,
    image_pixels,
    owner_image,
    pack_image_result,
    is_image_empty,
    set_playback,
    restore_image_content,
    has_other_image_user,
)
from ...preferences import addon_preferences
from .brush import PAINT_SETTINGS_BY_MODE, active_brush, set_tool_texture

CLIPBOARD_CONTENT_PROPERTY = "anyimage_clipboard_content_sha256"
REFERENCE_IMAGE_SIZE = 5.0
NODE_HEADER_HEIGHT = 20.0
NODE_TYPES = {
    "CompositorNodeTree": "CompositorNodeImage",
    "ShaderNodeTree": "ShaderNodeTexImage",
    "GeometryNodeTree": "GeometryNodeImageTexture",
}
WORLD_TEXTURE_NODE_TYPE = "ShaderNodeTexEnvironment"
IMAGE_NODE_TYPES = {*NODE_TYPES.values(), WORLD_TEXTURE_NODE_TYPE, "GeometryNodeInputImage"}


@contextmanager
def clipboard_source(image_data, suffix):
    """Keep the source file available until the pasted image is committed."""
    image_hash = hashlib.sha256(image_data).hexdigest()
    existing = _find_packed_clipboard_image(image_hash)
    if existing is not None:
        yield existing
        return
    with tempfile.TemporaryDirectory(prefix="blender-clipboard-") as directory:
        path = Path(directory) / ("clipboard" + suffix)
        path.write_bytes(image_data)
        image = bpy.data.images.load(str(path), check_existing=False)
        try:
            image.name = "Clipboard"
            image[CLIPBOARD_HASH_PROPERTY] = image_hash
            image[CLIPBOARD_CONTENT_PROPERTY] = _clipboard_content_hash(image)
            yield image
        finally:
            if image.users == 0:
                bpy.data.images.remove(image)


def _find_packed_clipboard_image(image_hash):
    for image in bpy.data.images:
        if image.get(CLIPBOARD_HASH_PROPERTY) != image_hash or not image.packed_files:
            continue
        baseline = image.get(CLIPBOARD_CONTENT_PROPERTY)
        if not baseline:
            continue
        try:
            if _clipboard_content_hash(image) == baseline:
                return image
        except (RuntimeError, ValueError, ReferenceError, OSError):
            continue
    return None


def _clipboard_content_hash(image):
    """Fingerprint current pixels and interpretation without changing the image."""
    digest = hashlib.sha256()
    digest.update(repr((tuple(image.size), image.colorspace_settings.name, image.alpha_mode)).encode())
    digest.update(image_pixels(image))
    return digest.hexdigest()


def target_for_context(context):
    area = getattr(getattr(context, "area", None), "type", None)
    if area == "VIEW_3D":
        mode = getattr(context, "mode", "OBJECT")
        if mode in PAINT_SETTINGS_BY_MODE:
            return "TOOL_TEXTURE"
        return "IMAGE_EMPTY" if mode == "OBJECT" else None
    if area == "NODE_EDITOR" and getattr(getattr(context, "space_data", None), "tree_type", None) in NODE_TYPES:
        return "NODE"
    return None


@dataclass
class ClipboardImageTarget:
    """Identify the existing image and optional brush receiving pasted content."""

    image: object
    owner: object
    brush: object = None


def replacement_for_context(context):
    """Resolve a single image owner and validate its editable datablocks."""
    target = target_for_context(context)
    if target == "IMAGE_EMPTY":
        selected = getattr(context, "selected_objects", ())
        if len(selected) != 1 or not is_image_empty(selected[0]):
            return None
        owner = selected[0]
    elif target == "NODE":
        space = context.space_data
        tree = getattr(space, "edit_tree", None) or getattr(space, "node_tree", None)
        if tree is None:
            return None
        selected = [node for node in tree.nodes if node.select]
        if len(selected) != 1 or selected[0].bl_idname not in IMAGE_NODE_TYPES:
            return None
        owner = selected[0]
    elif target == "TOOL_TEXTURE":
        return replacement_for_brush(active_brush(context))
    else:
        return None
    return replacement_for_owner(owner)


def replacement_for_brush(brush):
    texture = getattr(brush, "texture", None)
    if texture is None or texture.type != "IMAGE":
        return None
    return replacement_for_owner(texture, brush)


def replacement_for_owner(owner, brush=None):
    """Validate the image binding shared by explicit and interactive paste."""
    if hasattr(owner, "inputs") and not hasattr(owner, "image"):
        socket = owner.inputs.get("Image")
        if socket is None or socket.is_linked:
            return None
    image = owner_image(owner)
    if image is None:
        return None
    owners = (brush, owner) if brush is not None else (owner.id_data,)
    if any(not owner.is_editable or owner.library is not None for owner in (*owners, image)):
        raise RuntimeError("The selected image and its owner must be editable")
    if image.source not in {"FILE", "GENERATED"}:
        raise RuntimeError("Clipboard replacement supports still images only")
    return ClipboardImageTarget(image, owner, brush)


def replace_pasted_image(target, image, scene):
    """Replace one owner's content, isolating images used by other owners."""
    if min(image.size) <= 0:
        raise RuntimeError("The clipboard image has invalid dimensions")
    brush_image = None
    source = target.image
    destination = source
    texture = None
    shared_texture = target.brush is not None and (
        target.brush.mask_texture == target.owner
        or any(user != target.brush and not isinstance(user, bpy.types.Screen)
               for user in bpy.data.user_map(subset={target.owner})[target.owner])
    )
    shared = shared_texture or has_other_image_user(target.owner)
    content = None
    try:
        if target.brush is not None and not image.is_float:
            brush_image = create_material_color_image(image, compensation=color_compensation(scene))
            image = brush_image
        if shared:
            destination = source.copy()
            destination.use_fake_user = False
        else:
            content = image_content_state(source)
        try:
            pack_image_result(image, destination, filepath=image.filepath_raw)
            if shared_texture:
                texture = target.owner.copy()
                texture.use_fake_user = False
                texture.image = destination
                target.brush.texture = texture
            elif shared:
                assign_owner_image(target.owner, destination)
            if target.brush is not None:
                target.brush.texture.update_tag()
                target.brush.update_tag()
        except Exception:
            if texture is not None:
                target.brush.texture = target.owner
                bpy.data.textures.remove(texture)
            elif shared:
                assign_owner_image(target.owner, source)
            if content is not None:
                restore_image_content(source, content)
            raise
        for key in (CLIPBOARD_HASH_PROPERTY, CLIPBOARD_CONTENT_PROPERTY):
            if key in destination:
                del destination[key]
        return destination
    finally:
        if destination != source and destination.users == 0:
            bpy.data.images.remove(destination)
        if brush_image is not None:
            bpy.data.images.remove(brush_image)


def paste_movie(context, path, location):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        if image.source != "MOVIE" or min(image.size) <= 0 or image.frame_duration < 1:
            raise ValueError("Cannot read the video")
        return add_reference_image(context, image, location)
    except Exception:
        bpy.data.images.remove(image)
        raise


def paste_in_editor(context, image, location):
    """Resolve the editor destination and return the image for UI feedback."""
    kind = target_for_context(context)
    if kind == "TOOL_TEXTURE":
        return set_tool_texture(context, image).image
    if kind == "IMAGE_EMPTY":
        paste_image(context, image, None, location)
    elif kind == "NODE":
        space = context.space_data
        tree = getattr(space, "edit_tree", None) or getattr(space, "node_tree", None)
        if tree is None:
            raise RuntimeError("The Node Editor has no editable node tree")
        if location is None:
            location = _node_location(context, None)
        paste_image(context, image, tree, location, node_type=_node_type_for_space(space))
    else:
        raise RuntimeError("Paste images from a 3D View or Node Editor")
    return image


def paste_image(context, image, target, location, *, node_type=None):
    """Create the requested owner and return it."""
    if isinstance(target, bpy.types.Brush):
        set_tool_texture(context, image)
        return active_brush(context)
    if not image.packed_file:
        image.pack()
    if target is None:
        return add_reference_image(context, image, location)
    if isinstance(target, bpy.types.World):
        target = target.node_tree
        node_type = WORLD_TEXTURE_NODE_TYPE
    if not target or not target.is_editable or target.bl_idname not in NODE_TYPES:
        raise ValueError("Expected an editable shader, geometry or compositor node tree")
    return create_image_node(target, node_type or NODE_TYPES[target.bl_idname], image, location)


def add_reference_image(context, image, location=None):
    if getattr(context, "mode", "OBJECT") != "OBJECT":
        raise RuntimeError(
            "Switch to Object Mode before pasting a reference image"
        )

    width, height = image.size
    if width <= 0 or height <= 0:
        raise RuntimeError("The clipboard image has invalid dimensions")

    reference = bpy.data.objects.new(image.name, None)
    reference.empty_display_type = "IMAGE"
    reference.use_empty_image_alpha = True
    reference.data = image
    reference.empty_display_size = REFERENCE_IMAGE_SIZE
    try:
        if getattr(image, "source", None) == "MOVIE":
            start = context.scene.frame_current
            set_playback(reference, (start, 0, image.frame_duration, True), scene_frame=start)
        context.collection.objects.link(reference)
        _place_in_view(context, reference, location)
        for obj in getattr(context, "selected_objects", ()):
            obj.select_set(False)
        reference.select_set(True)
        context.view_layer.objects.active = reference
    except Exception:
        bpy.data.objects.remove(reference, do_unlink=True)
        raise
    space = context.space_data
    if space and space.type == "VIEW_3D" and getattr(addon_preferences(context), "auto_material_preview", True):
        space.overlay.show_overlays = True
        space.overlay.show_extras = True
    return reference


def _place_in_view(context, target_object, location=None):
    if location is None:
        location = context.scene.cursor.location
    target_object.location = location
    region_data = getattr(context, "region_data", None)
    if region_data is not None:
        target_object.rotation_euler = region_data.view_rotation.to_euler()


def create_image_node(node_tree, node_type, image, location):
    node = node_tree.nodes.new(node_type)
    try:
        assign_owner_image(node, image)
        node.location = (0, 0) if location is None else location[:2]
        for other in node_tree.nodes:
            other.select = other == node
        node_tree.nodes.active = node
    except Exception:
        node_tree.nodes.remove(node)
        raise
    return node


def _node_type_for_space(space):
    if space.tree_type == "ShaderNodeTree":
        owner = getattr(getattr(space, "id", None), "bl_rna", None)
        if getattr(space, "shader_type", None) == "WORLD" or getattr(owner, "identifier", None) == "World":
            return WORLD_TEXTURE_NODE_TYPE
    return NODE_TYPES.get(space.tree_type)


def _node_location(context, event):
    view = getattr(getattr(context, "region", None), "view2d", None)
    if event is None or view is None:
        cursor = getattr(context.space_data, "cursor_location", None)
        return (0.0, 0.0) if cursor is None else cursor
    x, y = view.region_to_view(event.mouse_region_x, event.mouse_region_y)
    system = getattr(getattr(context, "preferences", None), "system", None)
    scale = float(getattr(system, "ui_scale", 1.0) or 1.0)
    return (x - NODE_HEADER_HEIGHT * 1.5) / scale, (y + NODE_HEADER_HEIGHT * 0.5) / scale


def paste_location(context, event=None):
    target = target_for_context(context)
    if target == "NODE":
        return _node_location(context, event)
    if target != "IMAGE_EMPTY":
        return None
    cursor_location = context.scene.cursor.location
    region = getattr(context, "region", None)
    region_data = getattr(context, "region_data", None)
    if event is None or region is None or region_data is None:
        return cursor_location.copy()

    from bpy_extras.view3d_utils import region_2d_to_location_3d

    return region_2d_to_location_3d(
        region,
        region_data,
        (event.mouse_region_x, event.mouse_region_y),
        cursor_location,
    )
