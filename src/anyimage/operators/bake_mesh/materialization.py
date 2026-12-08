"""Build the mesh atlas and convert normal textures to tangent space."""

import bpy
import numpy as np

from ...common.bake import BAKE_MARGIN, bake_context
from ...common.hdr_image import source_encoded_rgba
from ...common.animation import current_frame
from ...common.image import (
    create_image_edit_result, has_other_image_user, image_content_state, image_pixels, is_animated_image,
    pack_image_result, restore_image_content,
)
from ...common.image_target import material_has_other_object_user
from .geometry import PROTOCOL_ATTRIBUTES, SINGLE_REGION_GROUPS, TARGET_UV, build_layout, isolate_bake_modifiers
from .materials import material_inputs


def build_color_tiles(image, tiles):
    """Copy tiles with rear and mirrored horizontal flips composed together."""
    width, height = image.size
    pixels = image_pixels(image).reshape(height, width, 4)
    if image.is_float and image.alpha_mode == "STRAIGHT" and image.colorspace_settings.name == "Linear Rec.709":
        # Blender associates float RGB in memory. Tile the straight EXR samples instead.
        pixels = source_encoded_rgba(image, pixels[::-1])[::-1]
    result = np.zeros((height * len(tiles), width * len(tiles[0]), 4), dtype=pixels.dtype)
    for y, row in enumerate(tiles):
        for x, region in enumerate(row):
            if region is not None:
                result[y * height:(y + 1) * height, x * width:(x + 1) * width] = (
                    pixels[:, ::-1] if region in (1, 2) else pixels)
    return result


def bake_tangent_normal(mesh, material, layer, matrix, size, normal_frame):
    """Bake the unscaled normal map in the atlas tangent basis."""
    image = bpy.data.images.new("Mesh bake normal", width=size[0], height=size[1],
                                alpha=True, float_buffer=True)
    temporary = None
    reduction = mesh.attributes.get("o_normal_reduction")
    try:
        image.colorspace_settings.name = "Non-Color"
        image.file_format = "OPEN_EXR"
        temporary = material.copy()
        tree = temporary.node_tree
        tree.animation_data_clear()
        bake_layer = tree.nodes[layer.name]
        bake_layer.inputs["Normal Texture"].links[0].from_node.image = normal_frame
        # The original layer applies strength, edge reduction and bump after baking.
        if reduction is not None:
            reduction.name = "_anyimage_bake_reduction"
        for name, value in (("Normal Scale", 1), ("Bump Scale", 0)):
            socket = bake_layer.inputs[name]
            for link in tuple(socket.links):
                tree.links.remove(link)
            socket.default_value = value
        shader = tree.nodes.new("ShaderNodeBsdfDiffuse")
        tree.links.new(bake_layer.outputs["Normal"], shader.inputs["Normal"])
        tree.links.new(shader.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
        target = tree.nodes.new("ShaderNodeTexImage")
        target.image = image
        tree.nodes.active = target
        with bake_context(mesh, temporary, matrix):
            result = bpy.ops.object.bake(
                type="NORMAL", normal_space="TANGENT", normal_r="POS_X", normal_g="POS_Y", normal_b="POS_Z",
                use_selected_to_active=False, uv_layer=mesh.uv_layers.active.name,
                margin=BAKE_MARGIN, margin_type="EXTEND",
            )
        if result != {"FINISHED"}:
            raise RuntimeError("Normal baking was cancelled")
        return image
    except Exception:
        bpy.data.images.remove(image, do_unlink=True)
        raise
    finally:
        if reduction is not None:
            reduction.name = "o_normal_reduction"
        if temporary is not None:
            bpy.data.materials.remove(temporary)


def materialize_mesh_and_textures(context, obj, modifiers):
    """Return a static mesh and update its color atlas and tangent normals.

    Keep the object mesh and modifiers unchanged for the operator to assign.
    Restore source images and material inputs if materialization fails.
    """
    inputs = material_inputs(obj, modifiers)
    material, layer = inputs.material, inputs.layer
    color, normal = inputs.color, inputs.normal
    single_region = modifiers[0].node_group.name in SINGLE_REGION_GROUPS
    mesh = None
    source_color = color.image
    source_normal = normal.image if normal is not None else None
    isolate_material = material_has_other_object_user(material, obj)
    isolated_images = {node.name: isolate_material or has_other_image_user(node)
                       for node in (color, normal) if node is not None}
    static_material = None
    updates = []
    originals = []
    transferred = False
    try:
        with isolate_bake_modifiers(context, obj, modifiers) as graph:
            mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(graph), preserve_all_data_layers=True, depsgraph=graph)
        if not mesh.polygons:
            raise ValueError("The evaluated image object has no faces")
        tiles = build_layout(mesh, single_region=single_region)
        if tiles != ((0,),) or is_animated_image(source_color):
            with current_frame(color) as frame:
                pixels = build_color_tiles(frame, tiles)
                size = (pixels.shape[1], pixels.shape[0])
                baked_color = create_image_edit_result(frame, pixels.ravel(), size)
            updates.append((color.name, source_color, baked_color))
            del pixels
            if baked_color.is_float and baked_color.alpha_mode == "STRAIGHT":
                baked_color.pack()
                baked_color.reload()
        bake_normal = normal is not None and (tiles != ((0,),) or layer.inputs["Object Space"].default_value)
        if bake_normal or is_animated_image(source_normal):
            with current_frame(normal) as frame:
                if bake_normal:
                    size = (frame.size[0] * len(tiles[0]), frame.size[1] * len(tiles))
                    baked_normal = bake_tangent_normal(mesh, material, layer, obj.matrix_world, size, frame)
                else:
                    baked_normal = create_image_edit_result(frame, image_pixels(frame), frame.size)
            updates.append((normal.name, source_normal, baked_normal))
        if not single_region:
            mesh.uv_layers.remove(mesh.uv_layers["UVMap"])
            mesh.uv_layers[TARGET_UV].name = "UVMap"
        mesh.uv_layers.active = mesh.uv_layers["UVMap"]
        mesh.uv_layers.active.active_render = True
        for name in tuple(mesh.attributes.keys()):
            if name in PROTOCOL_ATTRIBUTES:
                mesh.attributes.remove(mesh.attributes[name])
        for name in PROTOCOL_ATTRIBUTES:
            if name in mesh:
                del mesh[name]
        static_material = material.copy() if isolate_material and updates else material
        mesh.materials.clear()
        mesh.materials.append(static_material)
        mesh.update()
        static_nodes = static_material.node_tree.nodes
        for node_name, source, result in updates:
            if isolated_images[node_name]:
                if not result.packed_file:
                    result.pack()
                originals.append((node_name, source, None))
                static_nodes[node_name].image = result
                result.name = source.name
            else:
                originals.append((node_name, source, image_content_state(source)))
                pack_image_result(result, source, filepath=None if is_animated_image(source) else source.filepath_raw)
        if bake_normal:
            static_nodes[layer.name].inputs["Object Space"].default_value = False
        transferred = True
        return mesh
    finally:
        if not transferred:
            for node_name, image, content in reversed(originals):
                static_material.node_tree.nodes[node_name].image = image
                if content is not None:
                    restore_image_content(image, content)
            if mesh is not None:
                bpy.data.meshes.remove(mesh)
            if static_material is not None and static_material != material:
                bpy.data.materials.remove(static_material)
        for _, _, image in updates:
            if image.users == 0:
                bpy.data.images.remove(image)
