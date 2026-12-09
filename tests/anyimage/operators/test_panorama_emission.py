"""Verify spatial panorama emission through baking."""

from types import SimpleNamespace
from unittest.mock import Mock

import bpy
import numpy as np
import pytest

from anyimage.common.image import image_pixels
from anyimage.common.material import create_image_material
from anyimage.operators.bake_mesh import BakeMesh
from nodes.O_AnyImage.O_AnyImage.shader.o_texture_to_layer import OTextureToLayer
from tests.support.mesh_bake import render_material
from tests.support.panorama import panorama


@pytest.fixture
def image_object():
    obj, _ = panorama(depth=np.linspace(.8, 1.3, 128)[None, :], subdivide=2)
    obj.data.from_pydata([(0, 0, 0)], [], [], shade_flat=False)
    OTextureToLayer.create_group()
    image = bpy.data.images.new("Panorama color", width=128, height=64, alpha=True)
    image.colorspace_settings.name = "sRGB"
    pixels = np.ones((64, 128, 4), np.float32)
    pixels[..., 1] = .5 + .3 * np.sin(2 * np.pi * (np.arange(128) + .5) / 128)
    pixels[..., 2] = (.2 + .3 * (np.arange(64) + .5) / 64)[:, None]
    image.pixels.foreach_set(pixels.ravel())
    material = create_image_material(image, texture_extension="REPEAT", emission_strength=1)
    # Keep the user-authored strength graph connected to the original material.
    nodes, links = material.node_tree.nodes, material.node_tree.links
    shader = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    layer = next(n for n in nodes if n.type == "GROUP")
    links.new(layer.outputs["Color"], shader.inputs["Emission Color"])
    strength = nodes.new("ShaderNodeMath")
    strength.operation = "ADD"
    strength.inputs[1].default_value = 1
    coordinates = nodes.new("ShaderNodeTexCoord")
    separate = nodes.new("ShaderNodeSeparateXYZ")
    links.new(coordinates.outputs["UV"], separate.inputs[0])
    links.new(separate.outputs["Y"], strength.inputs[0])
    links.new(strength.outputs[0], shader.inputs["Emission Strength"])
    obj.data.materials.append(material)
    obj["o_image_object"] = True
    obj.location = (.1, .2, .1)
    obj.rotation_euler.z = .4
    obj.scale = (1.2, .8, 1)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    layer = next(node for node in material.node_tree.nodes if node.type == "GROUP")
    for name in ("Roughness", "Alpha", "Normal"):
        for link in tuple(layer.outputs[name].links):
            material.node_tree.links.remove(link)
    obj.update_tag(refresh={"DATA"})
    bpy.context.view_layer.update()
    yield obj
    bpy.ops.wm.read_factory_settings(use_empty=True)


@pytest.mark.parametrize("shared", [False, True])
def test_panorama_preserves_emission_graph(image_object, shared, tmp_path):
    obj = image_object
    original = obj.active_material
    if shared:
        other = obj.copy()
        other.data = obj.data.copy()
        bpy.context.collection.objects.link(other)
        other.hide_render = True
        other.select_set(False)
    direction = (-1, 0, 0) if shared else (0, -1, 0)
    before = render_material(obj, tmp_path / "before.exr", direction, channel="Emission")
    assert BakeMesh.execute(SimpleNamespace(report=Mock()), bpy.context) == {"FINISHED"}
    shader = next(n for n in obj.active_material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    assert shader.inputs["Emission Strength"].links[0].from_node.type == "MATH"
    assert shader.inputs["Emission Color"].links[0].from_node.type == "GROUP"
    assert obj.active_material == original
    if shared:
        assert other.active_material == original
    after = render_material(obj, tmp_path / "after.exr", direction, channel="Emission")
    from scipy.ndimage import binary_erosion
    visible = binary_erosion(before[..., 0] > 1, iterations=3)
    assert visible.any()
    np.testing.assert_allclose(after[visible, :3], before[visible, :3], atol=.02)


def test_panorama_discards_mask_emission_and_keeps_smooth_faces(image_object):
    obj = image_object
    depth = bpy.data.images["Radial Depth"]
    pixels = image_pixels(depth).reshape(64, 128, 4)
    pixels[..., 3] = .95
    depth.pixels.foreach_set(pixels.ravel())
    obj.update_tag(refresh={"DATA"})
    bpy.context.view_layer.update()
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    assert mesh.attributes["o_emission"].data[0].value == pytest.approx(.05, abs=.001)
    assert BakeMesh.execute(SimpleNamespace(report=Mock()), bpy.context) == {"FINISHED"}
    assert "o_emission" not in obj.data.attributes
    assert "sharp_face" not in obj.data.attributes
    assert all(face.use_smooth for face in obj.data.polygons)
