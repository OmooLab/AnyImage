"""Resolve and commit image edits for image owners."""

from dataclasses import dataclass
from uuid import uuid4
from weakref import WeakValueDictionary

import bpy

from .image import (
    TEMPORARY_IMAGE_PREVIEW_PROPERTY,
    image_content_state,
    pack_image_result,
    is_static_image,
    owner_image,
    set_playback,
    is_animated_image,
    is_image_empty,
    replace_image,
    restore_image_content,
)

_image_targets = WeakValueDictionary()


def _editable_texture(node, types):
    return (
        node is not None
        and node.bl_idname in types
        and node.id_data.is_editable
        and node.image is not None
        and node.image.is_editable
    )


def active_texture_node(context):
    """Return the editable texture in the current material or World shader tree."""
    space = getattr(context, "space_data", None)
    if (
        getattr(space, "type", None) != "NODE_EDITOR"
        or getattr(space, "tree_type", None) != "ShaderNodeTree"
    ):
        return None
    shader = getattr(space, "shader_type", None)
    owner = getattr(space, "id", None)
    if shader == "WORLD" and isinstance(owner, bpy.types.World):
        types = {"ShaderNodeTexEnvironment", "ShaderNodeTexImage"}
    elif shader == "OBJECT" and isinstance(owner, bpy.types.Material):
        types = {"ShaderNodeTexImage"}
    else:
        return None
    tree = space.edit_tree
    node = tree.nodes.active if tree is not None else None
    return node if _editable_texture(node, types) else None


def is_image_object(obj):
    """Return whether an object declares the AnyImage image capability."""
    get = getattr(obj, "get", None)
    return (
        getattr(obj, "type", None) == "MESH"
        and get is not None
        and bool(get("o_image_object", False))
    )


def object_image_texture(obj):
    """Find a connected texture in the current material, preferring a color image."""
    material = getattr(obj, "active_material", None)
    tree = getattr(material, "node_tree", None)
    if tree is None or not tree.is_editable:
        return None
    engine = bpy.context.scene.render.engine
    target = {"CYCLES": "CYCLES", "BLENDER_EEVEE_NEXT": "EEVEE"}.get(engine, "ALL")
    output = tree.get_output_node(target)
    if output is None:
        return None

    connected = set()
    visited = set()

    def trace(socket, groups):
        for link in socket.links:
            source = link.from_socket
            key = (source, groups)
            if not link.is_valid or link.is_muted or key in visited:
                continue
            visited.add(key)
            node = source.node
            if node.mute:
                inputs = [edge.from_socket for edge in node.internal_links if edge.to_socket == source]
            elif node.type == "GROUP" and node.node_tree:
                group_output = next((n for n in node.node_tree.nodes
                                     if n.type == "GROUP_OUTPUT" and n.is_active_output), None)
                if group_output:
                    for port in group_output.inputs:
                        if port.identifier == source.identifier:
                            trace(port, groups + (node,))
                continue
            elif node.type == "GROUP_INPUT" and groups:
                for port in groups[-1].inputs:
                    if port.identifier == source.identifier:
                        trace(port, groups[:-1])
                continue
            else:
                if node.type == "TEX_IMAGE" and not groups and node.image and node.image.is_editable:
                    connected.add(node)
                inputs = node.inputs
            for port in inputs:
                if port.enabled and port.is_linked:
                    trace(port, groups)

    for socket in output.inputs:
        trace(socket, ())
    candidates = [node for node in tree.nodes if node in connected]
    return next((node for node in candidates if "color" in node.image.name.casefold()),
                candidates[0] if candidates else None)


def image_edit_owner(context):
    """Resolve the editor's image owner without falling back across editors."""
    editor = getattr(getattr(context, "space_data", None), "type", None)
    if editor == "OUTLINER":
        return None
    if editor == "NODE_EDITOR":
        owner = active_texture_node(context)
    else:
        obj = getattr(context, "object", None)
        owner = obj if is_image_empty(obj) else object_image_texture(obj)
    if owner is not None and owner_image(owner).get(TEMPORARY_IMAGE_PREVIEW_PROPERTY):
        return None
    return owner


def editable_ai_image(context):
    image = owner_image(image_edit_owner(context))
    return image if is_animated_image(image) or is_static_image(image) else None


def _require_editable_image(owner):
    image = owner_image(owner)
    if (image is None or not image.is_editable or image.get(TEMPORARY_IMAGE_PREVIEW_PROPERTY)
            or not (is_animated_image(image) or is_static_image(image))):
        raise ValueError("The target has no editable image")


def explicit_image_owner(source):
    """Resolve an editable object or texture node without using the current selection."""
    if isinstance(source, bpy.types.Object) and source.is_editable:
        owner = source if is_image_empty(source) else object_image_texture(source)
    elif isinstance(source, bpy.types.Node) and _editable_texture(
        source, {"ShaderNodeTexImage", "ShaderNodeTexEnvironment"}
    ):
        owner = source
    else:
        raise ValueError("Expected an editable Image Empty, textured object or shader texture node")
    _require_editable_image(owner)
    return owner


def push_edit_undo(label):
    if "FINISHED" not in bpy.ops.ed.undo_push(message=label):
        raise RuntimeError(f"Unable to create the {label} Undo step")


def prepare_image_undo(*images):
    """Preserve all unsaved source pixels in one Undo step before an edit."""
    from contextlib import ExitStack
    from pathlib import Path
    import tempfile
    from .hdr_image import save_image_exr

    dirty = dict.fromkeys(image for image in images if image.is_dirty or image.source == "GENERATED")
    if not dirty:
        return
    with ExitStack() as stack:
        for image in dirty:
            state = image_content_state(image)
            stack.callback(restore_image_content, image, state)
            if image.is_float and not image.colorspace_settings.is_data and state["colorspace"] != "Linear Rec.709":
                # Float buffers are scene-linear. The packed file must match the Image's color space.
                with tempfile.TemporaryDirectory(prefix="anyimage-undo-") as directory:
                    path = Path(directory) / "source.exr"
                    save_image_exr(image, path, state["colorspace"])
                    data = path.read_bytes()
                image.pack(data=data, data_len=len(data))
            else:
                image.pack()
        if "FINISHED" not in bpy.ops.ed.undo_push(message="Before image edit"):
            raise RuntimeError("Unable to preserve the source image for Undo")


@dataclass
class ImageEditTarget:
    """Hold main-thread RNA identities for a single asynchronous image edit."""

    owner: object
    image: object
    tree: object = None
    node_identity: str = ""
    object_owner: object = None
    material: object = None
    material_slot: int = -1

    @classmethod
    def bind(cls, context):
        owner = image_edit_owner(context)
        if owner is None:
            raise RuntimeError("Select an Image Empty or a shader texture with an image")
        _require_editable_image(owner)
        if is_image_empty(owner) or getattr(getattr(context, "space_data", None), "type", None) == "NODE_EDITOR":
            return cls._bind(owner)
        return cls._bind(owner, context.object)

    @classmethod
    def from_source(cls, source):
        owner = explicit_image_owner(source)
        return cls._bind(owner, source if owner is not source else None)

    @classmethod
    def _bind(cls, owner, object_owner=None):
        image = owner_image(owner)
        tree = None if is_image_empty(owner) else owner.id_data
        material_slot = object_owner.active_material_index if object_owner is not None else -1
        material = object_owner.active_material if object_owner is not None else None
        identity = ""
        if tree is not None:
            identity = owner.get("anyimage_identity")
            if not identity:
                identity = uuid4().hex
                owner["anyimage_identity"] = identity
        key = (object_owner or owner).as_pointer()
        target = cls(owner, image, tree, identity, object_owner, material, material_slot)
        if is_animated_image(image):
            return target
        pending = _image_targets.get(key)
        if pending == target:
            target = pending
        else:
            _image_targets[key] = target
        return target

    def validate_binding(self):
        """Reject a removed owner or a changed image assignment."""
        try:
            if self.tree is None:
                valid = is_image_empty(self.owner) and self.owner.data == self.image
            else:
                # 删除后的节点引用可能仍持有地址，只读取当前集合中节点的属性。
                valid = (
                    self.tree.is_editable
                    and self.image.is_editable
                    and any(
                        node == self.owner
                        and node.get("anyimage_identity") == self.node_identity
                        and node.image == self.image
                        for node in self.tree.nodes
                    )
                )
                if valid and self.object_owner is not None:
                    slots = self.object_owner.material_slots
                    valid = (
                        0 <= self.material_slot < len(slots)
                        and slots[self.material_slot].material == self.material
                        and self.material.node_tree == self.tree
                        and object_image_texture(self.object_owner) == self.owner
                    )
            if valid:
                return
        except ReferenceError:
            pass
        raise RuntimeError("The source image target is no longer available or has changed")

    def commit(self, result_image, *, prepare_undo=False, timing=None, show_alpha=False):
        """Commit an owned, fully prepared image through the target transaction."""
        try:
            self.validate_binding()
            if show_alpha and result_image.alpha_mode in {"NONE", "CHANNEL_PACKED"}:
                result_image.alpha_mode = "STRAIGHT"
            if prepare_undo:
                prepare_image_undo(self.image)
        except Exception:
            bpy.data.images.remove(result_image)
            raise
        if self.object_owner is not None and material_has_other_object_user(
            self.material,
            self.object_owner,
        ):
            image = self._commit_isolated_material(result_image, timing)
        else:
            image = replace_image(self.owner, result_image, timing=timing)
        if show_alpha and is_image_empty(self.owner):
            self.owner.use_empty_image_alpha = True
        # Pending edits of the same owner follow only our successful replacements.
        self.image = image
        return image

    def _commit_isolated_material(self, result_image, timing=None):
        """Copy a shared material before committing this object's Color result."""
        slot = self.object_owner.material_slots[self.material_slot]
        original_link = slot.link
        material = None
        try:
            material = self.material.copy()
            node = material.node_tree.nodes[self.owner.name]
            if timing is None:
                pack_image_result(result_image)
            node.image = result_image
            if timing is not None:
                set_playback(node, timing)
            if self.object_owner.data.users > 1:
                slot.link = "OBJECT"
            slot.material = material
        except Exception:
            slot.material = self.material
            slot.link = original_link
            if material is not None:
                bpy.data.materials.remove(material)
            bpy.data.images.remove(result_image)
            raise
        self.material = material
        self.tree = material.node_tree
        self.owner = node
        return result_image


def material_has_other_object_user(material, target):
    """Return whether another object uses the target object's material."""
    return any(
        obj != target
        and any(slot.material == material for slot in obj.material_slots)
        for obj in bpy.data.objects
    )
