"""Build the mesh atlas and convert normal textures to tangent space."""

import bpy
import numpy as np

from ...common.bake import BAKE_MARGIN, bake_context
from ...common.hdr_image import source_encoded_rgba
from ...common.animation import current_frame
from ...common.image import (
    create_image_edit_result, has_other_image_user, image_content_state, image_rgba, is_animated_image,
    pack_image_result, restore_image_content,
)
from ...common.material import IMAGE_MATERIAL_NODE_GROUP_NAME
from ...common.image_target import material_has_other_object_user
from .geometry import PROTOCOL_ATTRIBUTES, SINGLE_REGION_GROUPS, TARGET_UV, build_layout, isolate_bake_modifiers


SHADELESS_NODE_GROUP_NAME = "O Shadeless"


def surface_color_texture(socket):
    """Follow the surface color connection to its image texture."""
    visited = set()
    while socket and socket.is_linked:
        link = socket.links[0]
        node = link.from_node
        if node in visited:
            break
        visited.add(node)
        if node.type == "TEX_IMAGE":
            if link.from_socket.name == "Color" and node.image:
                return node
            break
        if node.type == "REROUTE":
            socket = node.inputs[0]
        elif node.type == "BSDF_PRINCIPLED":
            socket = node.inputs["Base Color"]
        elif node.type == "GROUP":
            group_name = getattr(node.node_tree, "name", "")
            if group_name == IMAGE_MATERIAL_NODE_GROUP_NAME and link.from_socket.name == "Color":
                socket = node.inputs.get("Color Texture")
            elif group_name == SHADELESS_NODE_GROUP_NAME:
                socket = node.inputs.get("Color")
            else:
                break
        else:
            socket = node.inputs.get("Color")
    return None


def material_inputs(obj, single_region):
    """Validate the generated material before preparing any replacement data."""
    if not obj.is_editable or obj.library is not None or obj.override_library is not None:
        raise ValueError("Bake Mesh requires an editable local object")
    if len(obj.data.materials) != 1 or obj.data.shape_keys is not None:
        raise ValueError("Bake Mesh requires one material and no shape keys")
    if obj.material_slots[0].link != "DATA":
        raise ValueError("Bake Mesh requires a mesh-linked material")
    material = obj.active_material
    if material is None or not material.is_editable or material.library is not None or material.override_library is not None:
        raise ValueError("Bake Mesh requires an editable local material")
    tree = material.node_tree
    output = tree.get_output_node("CYCLES") if tree and tree.is_editable else None
    if output is None:
        raise ValueError("Bake Mesh requires an editable material with a surface output")
    surface = output.inputs["Surface"]
    layers = [node for node in active_material_nodes(tree)
              if node.type == "GROUP" and node.node_tree is not None
              and node.node_tree.name == IMAGE_MATERIAL_NODE_GROUP_NAME]
    if len(layers) == 1:
        layer = layers[0]
        color = surface_color_texture(layer.inputs.get("Color Texture"))
    elif not layers and single_region:
        layer = None
        color = surface_color_texture(surface)
    else:
        raise ValueError("Bake Mesh requires one O Texture to Layer")
    if color is None:
        raise ValueError("The Color texture is missing")
    if layer is None:
        return material, color, None, None
    normal = None
    socket = layer.inputs.get("Normal Texture")
    if socket is not None and socket.is_linked:
        normal = socket.links[0].from_node
        if (normal.type != "TEX_IMAGE" or normal.image is None or normal.image == color.image
                or socket.links[0].from_socket != normal.outputs["Color"]):
            raise ValueError("Bake Mesh requires a separate Normal image")
        if layer.inputs["Object Space"].is_linked:
            raise ValueError("Bake Mesh requires a fixed normal space")
    for node in (color, normal):
        if node is None or (single_region and node == color):
            continue
        if not is_animated_image(node.image) and (node.image.source not in {"FILE", "GENERATED"} or min(node.image.size) < 1):
            raise ValueError("Bake Mesh requires loaded static images")
        if not node.image.is_editable or node.image.library is not None:
            raise ValueError("Bake Mesh requires editable local images")
        if node.projection != "FLAT":
            raise ValueError("Bake Mesh requires flat UV image textures")
        if node.inputs["Vector"].is_linked:
            source = node.inputs["Vector"].links[0].from_node
            if source.type != "UVMAP" or source.uv_map != "UVMap":
                raise ValueError("Bake Mesh requires the UVMap texture coordinates")
    return material, color, layer, normal


def active_material_nodes(tree):
    """Return all nodes feeding active material outputs."""
    pending = [node for node in tree.nodes if node.type == "OUTPUT_MATERIAL" and node.is_active_output]
    used = set()
    while pending:
        node = pending.pop()
        if node in used:
            continue
        used.add(node)
        pending.extend(link.from_node for socket in node.inputs for link in socket.links)
    return used


def build_color_tiles(image, tiles):
    """Copy tiles with rear and mirrored horizontal flips composed together."""
    width, height = image.size
    pixels = image_rgba(image)
    if image.is_float and image.alpha_mode == "STRAIGHT" and image.colorspace_settings.name == "Linear Rec.709":
        # Blender associates float RGB in memory. Tile the straight EXR samples instead.
        pixels = source_encoded_rgba(image, pixels)
    result = np.zeros((height * len(tiles), width * len(tiles[0]), 4), dtype=pixels.dtype)
    # Atlas rows are ordered from the UV origin at the bottom.
    for y, row in enumerate(reversed(tiles)):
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
    try:
        image.colorspace_settings.name = "Non-Color"
        image.file_format = "OPEN_EXR"
        temporary = material.copy()
        tree = temporary.node_tree
        tree.animation_data_clear()
        bake_layer = tree.nodes[layer.name]
        bake_layer.inputs["Normal Texture"].links[0].from_node.image = normal_frame
        # Bake mesh-dependent normals while keeping material controls live.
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
        if temporary is not None:
            bpy.data.materials.remove(temporary)


def materialize_mesh_and_textures(context, obj, modifiers):
    """Return a static mesh and update its color atlas and tangent normals.

    Keep the object mesh and modifiers unchanged for the operator to assign.
    Restore source images and material inputs if materialization fails.
    """
    if not modifiers:
        raise ValueError("Select an image object with a supported Geometry Nodes prefix")
    single_region = modifiers[0].node_group.name in SINGLE_REGION_GROUPS
    material, color, layer, normal = material_inputs(obj, single_region)
    mesh = None
    source_color = color.image
    source_normal = normal.image if normal is not None else None
    isolate_material = material_has_other_object_user(material, obj)
    isolated_images = {node.name: isolate_material or has_other_image_user(node)
                       for node in (color, normal) if node is not None}
    static_material = None
    updates = []
    originals = []
    try:
        with isolate_bake_modifiers(context, obj, modifiers) as graph:
            mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(graph), preserve_all_data_layers=True, depsgraph=graph)
        if not mesh.polygons:
            raise ValueError("The evaluated image object has no faces")
        tiles = build_layout(mesh, single_region=single_region)
        if tiles != ((0,),) or is_animated_image(source_color):
            with current_frame(color, context.scene.frame_current) as frame:
                pixels = build_color_tiles(frame, tiles)
                baked_color = create_image_edit_result(frame, pixels)
            updates.append((color.name, source_color, baked_color))
            del pixels
            if baked_color.is_float and baked_color.alpha_mode == "STRAIGHT":
                baked_color.pack()
                baked_color.reload()
        bake_normal = normal is not None and (
            tiles != ((0,),) or layer.inputs["Object Space"].default_value or "o_normal_reduction" in mesh.attributes
        )
        if bake_normal or is_animated_image(source_normal):
            with current_frame(normal, context.scene.frame_current) as frame:
                if bake_normal:
                    size = (frame.size[0] * len(tiles[0]), frame.size[1] * len(tiles))
                    baked_normal = bake_tangent_normal(mesh, material, layer, obj.matrix_world, size, frame)
                else:
                    baked_normal = create_image_edit_result(frame, image_rgba(frame))
            updates.append((normal.name, source_normal, baked_normal))
        if not single_region:
            mesh.uv_layers.remove(mesh.uv_layers["UVMap"])
            mesh.uv_layers[TARGET_UV].name = "UVMap"
        mesh.uv_layers.active = mesh.uv_layers["UVMap"]
        mesh.uv_layers.active.active_render = True
        if modifiers[0].node_group.name == "O Depth Panorama":
            emission = mesh.attributes.get("o_emission")
            if emission is not None:
                mesh.attributes.remove(emission)
        for name in PROTOCOL_ATTRIBUTES:
            if name in mesh.attributes:
                mesh.attributes.remove(mesh.attributes[name])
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
        return mesh
    except BaseException:
        for node_name, image, content in reversed(originals):
            static_material.node_tree.nodes[node_name].image = image
            if content is not None:
                restore_image_content(image, content)
        if mesh is not None:
            bpy.data.meshes.remove(mesh)
        if static_material is not None and static_material != material:
            bpy.data.materials.remove(static_material)
        raise
    finally:
        for _, _, image in updates:
            if image.users == 0:
                bpy.data.images.remove(image)
