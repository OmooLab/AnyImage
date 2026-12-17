"""Bake an image object into a textured static mesh."""

import bpy

from ...common.image_target import push_edit_undo
from ...common.node import get_modifier_input
from .geometry import PROTOCOL_ATTRIBUTES, mesh_bake_modifiers
from .materials import materialize_mesh_and_textures


def bake_image_object(context, obj):
    """Replace the image geometry in place and keep later modifiers."""
    modifiers = mesh_bake_modifiers(obj)
    depth_images = set()
    for modifier in modifiers:
        for socket in modifier.node_group.interface.items_tree:
            if (socket.item_type == "SOCKET" and socket.in_out == "INPUT"
                    and socket.name == "Depth Image" and socket.socket_type == "NodeSocketImage"):
                image = get_modifier_input(modifier, socket.identifier)
                if image is not None:
                    depth_images.add(image)
    mesh = materialize_mesh_and_textures(context, obj, modifiers)
    source_mesh = obj.data
    obj.data = mesh
    for modifier in modifiers:
        obj.modifiers.remove(modifier)
    del obj["o_image_object"]
    for name in tuple(obj.keys()):
        if name in PROTOCOL_ATTRIBUTES:
            del obj[name]
    obj.update_tag(refresh={"DATA"})
    if source_mesh.users == 0:
        bpy.data.meshes.remove(source_mesh)
    for image in depth_images:
        if image.users == 0:
            bpy.data.images.remove(image)


def bake_mesh(obj):
    """Bake the specified image object in place and return it."""
    context = bpy.context
    if context.mode != "OBJECT":
        raise ValueError("Bake Mesh requires Object Mode")
    if not isinstance(obj, bpy.types.Object) or context.view_layer.objects.get(obj.name) != obj:
        raise ValueError("Bake Mesh requires an object in the current view layer")
    bake_image_object(context, obj)
    push_edit_undo(BakeMesh.bl_label)
    return obj


class BakeMesh(bpy.types.Operator):
    bl_idname = "anyimage.bake_mesh"
    bl_label = "Bake Mesh"
    bl_description = "Apply image geometry, tile color textures and bake tangent-space normals"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return getattr(context, "mode", None) == "OBJECT" and bool(mesh_bake_modifiers(getattr(context, "object", None)))

    def execute(self, context):
        try:
            bake_image_object(context, context.object)
        except (RuntimeError, ValueError, TypeError, MemoryError, ReferenceError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}
