"""Create Blender material nodes for image results."""

import bpy

from .color_image import estimate_highlight_threshold
from .image import image_base_name, set_playback
from .node import load_node_group


IMAGE_MATERIAL_NODE_GROUP_NAME = "O Texture to Layer"


def create_image_shader(material, emission_strength=0.0):
    """Set up the shared Principled surface for image materials."""
    material.use_nodes = True
    material.use_backface_culling = False
    material.surface_render_method = "DITHERED"
    tree = material.node_tree
    tree.nodes.clear()
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    shader.location = (100.0, 300.0)
    shader.inputs["IOR"].default_value = 1.2
    shader.inputs["Emission Strength"].default_value = emission_strength
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (500.0, 300.0)
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    return shader


def create_image_texture(nodes, image, y, extension="EXTEND"):
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.interpolation = "Linear"
    texture.extension = extension
    texture.location = (-700.0, y)
    return texture


def create_image_material(
    color_image,
    *,
    normal_image=None,
    normal_space="TANGENT",
    panorama=False,
    highlight_threshold=None,
    material_name=None,
    timing=None,
    scene_frame=None,
):
    if color_image.source == "GENERATED" or color_image.is_dirty:
        color_image.pack()
    material = bpy.data.materials.new(material_name or image_base_name(color_image))
    try:
        shader = create_image_shader(material, emission_strength=1.0 if panorama else 0.0)
        nodes = material.node_tree.nodes
        links = material.node_tree.links
        texture_extension = "REPEAT" if panorama else "EXTEND"
        color_texture = create_image_texture(nodes, color_image, 300.0, texture_extension)
        material_inputs = nodes.new("ShaderNodeGroup")
        material_inputs.node_tree = load_node_group(IMAGE_MATERIAL_NODE_GROUP_NAME)
        material_inputs.width = material_inputs.node_tree.default_group_node_width
        material_inputs.location = (-300.0, 300.0)
        if highlight_threshold is None:
            highlight_threshold = estimate_highlight_threshold(color_image, panorama=panorama)
        material_inputs.inputs["Highlight Threshold"].default_value = highlight_threshold
        if panorama:
            material_inputs.inputs["Bump Scale"].default_value = 1.0
        if timing is not None:
            color_image.source = "SEQUENCE"
            set_playback(color_texture, timing, scene_frame=scene_frame)
        if normal_space not in {"TANGENT", "OBJECT"}:
            raise ValueError(f"Unsupported normal space: {normal_space}")
        # Without a normal texture, the neutral tangent input follows the mesh.
        material_inputs.inputs["Object Space"].default_value = normal_image is not None and normal_space == "OBJECT"
        links.new(color_texture.outputs["Color"], material_inputs.inputs["Color Texture"])
        links.new(color_texture.outputs["Alpha"], material_inputs.inputs["Alpha Texture"])
        if normal_image is not None:
            normal_texture = create_image_texture(nodes, normal_image, 0.0, texture_extension)
            links.new(normal_texture.outputs["Color"], material_inputs.inputs["Normal Texture"])

        links.new(material_inputs.outputs["Color"], shader.inputs["Base Color"])
        links.new(material_inputs.outputs["Emission"], shader.inputs["Emission Color"])
        links.new(material_inputs.outputs["Alpha"], shader.inputs["Alpha"])
        links.new(material_inputs.outputs["Normal"], shader.inputs["Normal"])
        links.new(material_inputs.outputs["Roughness"], shader.inputs["Roughness"])

        return material
    except Exception:
        bpy.data.materials.remove(material, do_unlink=True)
        raise
