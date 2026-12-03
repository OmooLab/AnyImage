"""Bake the active image object into a textured static mesh."""

import bpy

from ...common.node import get_modifier_input
from .geometry import PROTOCOL_ATTRIBUTES, mesh_bake_modifiers
from .materialization import materialize_mesh_and_textures


class BakeMesh(bpy.types.Operator):
    bl_idname = "anyimage.bake_mesh"
    bl_label = "Bake Mesh"
    bl_description = "Apply image geometry, tile color textures and bake tangent-space normals"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return getattr(context, "mode", None) == "OBJECT" and bool(mesh_bake_modifiers(getattr(context, "object", None)))

    def execute(self, context):
        obj = context.object
        depth_images = set()
        try:
            modifiers = mesh_bake_modifiers(obj)
            for modifier in modifiers:
                for socket in modifier.node_group.interface.items_tree:
                    if (socket.item_type == "SOCKET" and socket.in_out == "INPUT"
                            and socket.name == "Depth Image" and socket.socket_type == "NodeSocketImage"):
                        image = get_modifier_input(modifier, socket.identifier)
                        if image is not None:
                            depth_images.add(image)
            mesh = materialize_mesh_and_textures(context, obj, modifiers)
        except (RuntimeError, ValueError, TypeError, MemoryError, ReferenceError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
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
        return {"FINISHED"}
