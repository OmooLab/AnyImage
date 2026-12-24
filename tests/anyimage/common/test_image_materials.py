import bpy
import numpy as np
import pytest

from anyimage.common import material as material_data
from tests.support.materials import image_layer
from tests.support.image_objects import _create_cutout_shape, _group_node


def test_generated_materials_use_implicit_uv_and_readable_layout():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    color = bpy.data.images.new("Color", width=4, height=2)
    normal = bpy.data.images.new("Normal", width=4, height=2)

    material = material_data.create_image_material(color, normal_image=normal)
    nodes = material.node_tree.nodes
    assert not any(node.bl_idname == "ShaderNodeUVMap" for node in nodes)
    assert all(not node.inputs["Vector"].is_linked for node in nodes if node.type == "TEX_IMAGE")
    assert all(node.extension == "EXTEND" for node in nodes if node.type == "TEX_IMAGE")
    texture_location = lambda image: tuple(next(
        node for node in nodes if node.type == "TEX_IMAGE" and node.image == image
    ).location)
    assert texture_location(color) == (-700.0, 300.0)
    assert texture_location(normal) == (-700.0, 0.0)
    assert tuple(next(node for node in nodes if node.type == "GROUP").location) == (-300.0, 300.0)
    assert tuple(next(node for node in nodes if node.type == "BSDF_PRINCIPLED").location) == (100.0, 300.0)
    assert tuple(next(node for node in nodes if node.type == "OUTPUT_MATERIAL").location) == (500.0, 300.0)
    layer = next(node for node in nodes if node.type == "GROUP")
    shader = next(node for node in nodes if node.type == "BSDF_PRINCIPLED")
    assert shader.inputs["Emission Strength"].default_value == 0.0
    assert layer.width == 190.0
    assert {
        (link.from_socket.name, link.to_socket.name)
        for link in material.node_tree.links
        if link.from_node == layer and link.to_node == shader
    } == {
        ("Color", "Base Color"), ("Emission", "Emission Color"),
        ("Alpha", "Alpha"), ("Normal", "Normal"),
        ("Roughness", "Roughness"),
    }


def test_image_layer_switches_between_tangent_and_object_space_normal():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    group = material_data.load_node_group(material_data.IMAGE_MATERIAL_NODE_GROUP_NAME)
    color = bpy.data.images.new("Color", width=2, height=2)
    normal_image = bpy.data.images.new("Normal", width=2, height=2)
    for space in ("OBJECT", "TANGENT"):
        material = material_data.create_image_material(
            color, normal_image=normal_image, normal_space=space,
        )
        layer = _group_node(group, material.node_tree)
        assert layer.inputs["Object Space"].default_value == (space == "OBJECT")
    assert {
        node.space for node in group.nodes if node.type == "NORMAL_MAP"
    } == {"TANGENT", "OBJECT"}


def test_cutout_material_surface_settings():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Cutout", width=16, height=16, alpha=True)
    source = bpy.data.objects.new("Cutout", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    source.empty_display_size = 2.0
    bpy.context.collection.objects.link(source)

    result = _create_cutout_shape(source, "FLAT", 0.1)

    assert not result.active_material.use_backface_culling
    assert result.active_material.surface_render_method == "DITHERED"
    shader = next(
        node
        for node in result.data.materials[0].node_tree.nodes
        if node.bl_idname == "ShaderNodeBsdfPrincipled"
    )
    assert np.isclose(shader.inputs["IOR"].default_value, 1.2)
    assert not shader.inputs["Specular IOR Level"].is_linked


def test_plane_material_uses_default_specular():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Plane", width=2, height=2, alpha=True)

    material = material_data.create_image_material(image)
    shader = next(
        node
        for node in material.node_tree.nodes
        if node.bl_idname == "ShaderNodeBsdfPrincipled"
    )
    assert np.isclose(shader.inputs["IOR"].default_value, 1.2)
    image_layer = _group_node(material_data.load_node_group(material_data.IMAGE_MATERIAL_NODE_GROUP_NAME), material.node_tree)
    assert image_layer.inputs["Bump Scale"].default_value == 0.0
    assert not shader.inputs["Specular IOR Level"].is_linked


def test_shared_conversion_images_use_blender_duplicate_suffix():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Poster", width=16, height=16)
    source = bpy.data.objects.new("Poster", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    bpy.context.collection.objects.link(source)

    other = source.copy()
    bpy.context.collection.objects.link(other)
    from anyimage.common.color_image import color_compensation, create_material_color_image
    first = create_material_color_image(source.data, compensation=color_compensation(bpy.context.scene))
    second = create_material_color_image(source.data, compensation=color_compensation(bpy.context.scene))

    assert first is not image
    assert second is not image
    assert first is not second
    assert first.name == "Poster_color.exr"
    assert second.name == "Poster_color.exr.001"


@pytest.mark.parametrize("has_normal", [False, True])
def test_object_normal_material_uses_image_or_geometry_and_follows_object_rotation(tmp_path, has_normal):
    from mathutils import Vector
    from tests.support.mesh_bake import render_material

    bpy.ops.wm.read_factory_settings(use_empty=True)
    expected = np.array((0.2, -0.3, 0.9))
    expected /= np.linalg.norm(expected)
    encoded = expected * 0.5 + 0.5
    normal = bpy.data.images.new("Object normal", width=4, height=2, float_buffer=True)
    normal.colorspace_settings.is_data = True
    normal.pixels.foreach_set(np.tile(np.array((*encoded, 1), np.float32), 8))
    color = bpy.data.images.new("Color", width=4, height=2)
    material = material_data.create_image_material(
        color, normal_image=normal if has_normal else None, normal_space="OBJECT")
    if not has_normal:
        expected = np.array((0, 0, 1))
    mesh = bpy.data.meshes.new("Normal probe")
    mesh.from_pydata([(-2, -2, 0), (2, -2, 0), (2, 2, 0), (-2, 2, 0)], [], [(0, 1, 2, 3)])
    mesh.materials.append(material)
    obj = bpy.data.objects.new("Normal probe", mesh)
    bpy.context.collection.objects.link(obj)
    obj.rotation_euler = (0.2, 0.1, 0.4)
    bpy.context.view_layer.update()
    pixels = render_material(obj, tmp_path / "normal.exr", (0, 0, 1))
    actual = pixels[24:40, 24:40, :3] * 2 - 1
    rotated = np.array(obj.matrix_world.to_3x3() @ Vector(expected))
    np.testing.assert_allclose(actual, np.broadcast_to(rotated, actual.shape), atol=1e-5)


def test_material_alpha_scale_defaults_to_one(image_layer):
    color = bpy.data.images.new("Alpha edge", width=2, height=2, alpha=True)
    result = material_data.create_image_material(color)
    layer = next(node for node in result.node_tree.nodes if node.type == "GROUP" and node.node_tree == image_layer)
    assert layer.inputs["Alpha Scale"].default_value == 1
    alpha_link = layer.outputs["Alpha"].links[0]
    assert alpha_link.to_node.type == "BSDF_PRINCIPLED"
    assert alpha_link.to_socket.name == "Alpha"
    layer.inputs["Alpha Scale"].default_value = 0.5
    second = material_data.create_image_material(color)
    second_layer = next(node for node in second.node_tree.nodes if node.type == "GROUP" and node.node_tree == image_layer)
    assert second_layer.inputs["Alpha Scale"].default_value == 1
    assert layer.inputs["Alpha Scale"].default_value == 0.5
