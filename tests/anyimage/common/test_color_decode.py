"""Verify color decoding against Cycles."""

import bpy
import numpy as np
import pytest

from anyimage.common import color_image, image as images


@pytest.fixture
def source():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Source_color.png", width=4, height=1, alpha=True)
    image.pixels.foreach_set([
        .2, .4, .8, .25, .9, .7, .3, 1, .5, .5, .5, 0, .1, .05, .2, .7,
    ])
    yield image
    bpy.ops.wm.read_factory_settings(use_empty=True)


def bake_texture_colors(image):
    """Sample the source through Cycles, independently of the image export path."""
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.render.bake.margin = 0
    mesh = bpy.data.meshes.new("Color card")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new()
    for loop, value in zip(uv.data, [(0, 0), (1, 0), (1, 1), (0, 1)]):
        loop.uv = value
    obj = bpy.data.objects.new("Color card", mesh)
    scene.collection.objects.link(obj)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    mat = bpy.data.materials.new("Color card")
    mat.use_nodes = True
    mesh.materials.append(mat)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.interpolation = "Closest"
    emission = nodes.new("ShaderNodeEmission")
    links.new(texture.outputs["Color"], emission.inputs["Color"])
    links.new(emission.outputs[0], nodes.get("Material Output").inputs["Surface"])
    target = nodes.new("ShaderNodeTexImage")
    target.image = bpy.data.images.new("Float samples", width=4, height=1, float_buffer=True)
    nodes.active = target
    bpy.ops.object.bake(type="EMIT")
    return images.image_rgba(target.image)[..., :3]


@pytest.mark.parametrize("space", [value for _, value in color_image.VIEW_TRANSFORM_COLOR_SPACES])
def test_inverse_decode_matches_cycles_with_hidden_colors(source, space):
    source.pack()
    try:
        source.colorspace_settings.name = space
    except TypeError:
        pytest.skip(f"Blender {bpy.app.version_string} does not provide {space}")
    rgba = images.image_rgba(source)
    baseline = (set(bpy.data.images), set(bpy.data.scenes))
    decoded = color_image.decode_color_image(source, space)
    assert (set(bpy.data.images), set(bpy.data.scenes)) == baseline
    np.testing.assert_array_equal(decoded[..., 3], rgba[..., 3])
    # Sample opaque colors so Cycles' alpha premultiplication cannot hide RGB.
    opaque = rgba.copy()
    opaque[..., 3] = 1
    source.pixels.foreach_set(np.flipud(opaque).ravel())
    source.update()
    np.testing.assert_allclose(
        decoded[..., :3], bake_texture_colors(source), rtol=5e-3, atol=1e-4,
    )


def test_failed_decode_restores_content_and_releases_resources(source, monkeypatch):
    source.pack()
    source.pixels[0] = .7
    before = images.image_pixels(source)
    packed = bytes(source.packed_file.data)
    resources = (set(bpy.data.images), set(bpy.data.scenes))

    def fail(*args, **kwargs):
        raise RuntimeError("Decode failed")

    monkeypatch.setattr(color_image.tempfile, "TemporaryDirectory", fail)
    with pytest.raises(RuntimeError, match="Decode failed"):
        color_image.decode_color_image(source, "AgX Base sRGB")
    np.testing.assert_array_equal(images.image_pixels(source), before)
    assert source.colorspace_settings.name == "sRGB"
    assert bytes(source.packed_file.data) == packed
    assert (set(bpy.data.images), set(bpy.data.scenes)) == resources


def test_float_decode_preserves_hdr_values_and_matches_cycles(source):
    image = bpy.data.images.new("HDR source", width=4, height=1, alpha=True, float_buffer=True)
    image.colorspace_settings.name = "Linear Rec.709"
    rgba = np.array([[[6, 2, 1, .5], [4, 4, 4, 1], [.2, .4, .8, 0], [1, 3, 5, .7]]], np.float32)
    image.pixels.foreach_set(rgba.ravel())
    decoded = color_image.decode_color_image(image, image.colorspace_settings.name)
    np.testing.assert_allclose(decoded, rgba, atol=1e-6)
    opaque = rgba.copy()
    opaque[..., 3] = 1
    image.pixels.foreach_set(opaque.ravel())
    np.testing.assert_allclose(decoded[..., :3], bake_texture_colors(image), atol=1e-5)
