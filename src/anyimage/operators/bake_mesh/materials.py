"""Locate the color and normal textures used by an image material."""

from dataclasses import dataclass

from ...common.color_image import require_static_color_image
from ...common.material import IMAGE_MATERIAL_NODE_GROUP_NAME
from .geometry import SINGLE_REGION_GROUPS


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


@dataclass
class MaterialInputs:
    material: object
    color: object
    layer: object = None
    normal: object = None


def material_inputs(obj, modifiers):
    """Validate the generated material before preparing any replacement data."""
    if not modifiers:
        raise ValueError("Select an image object with a supported Geometry Nodes prefix")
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
    single_region = modifiers[0].node_group.name in SINGLE_REGION_GROUPS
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
    require_static_color_image(color.image)
    if layer is None:
        return MaterialInputs(material, color)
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
        if node.image.source not in {"FILE", "GENERATED"} or min(node.image.size) < 1:
            raise ValueError("Bake Mesh requires loaded static images")
        if not node.image.is_editable or node.image.library is not None:
            raise ValueError("Bake Mesh requires editable local images")
        if node.projection != "FLAT":
            raise ValueError("Bake Mesh requires flat UV image textures")
        if node.inputs["Vector"].is_linked:
            source = node.inputs["Vector"].links[0].from_node
            if source.type != "UVMAP" or source.uv_map != "UVMap":
                raise ValueError("Bake Mesh requires the UVMap texture coordinates")
    return MaterialInputs(material, color, layer, normal)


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
