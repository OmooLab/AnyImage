from types import SimpleNamespace
import bpy
import numpy as np
import pytest
from PIL import Image


from anyimage.common import color_image as color_images
from anyimage.common import image as images
from anyimage.common import material


@pytest.fixture
def color_data():
    original_images = set(bpy.data.images)
    original_materials = set(bpy.data.materials)
    original_objects = set(bpy.data.objects)
    yield
    for obj in set(bpy.data.objects) - original_objects:
        bpy.data.objects.remove(obj, do_unlink=True)
    for item in set(bpy.data.materials) - original_materials:
        bpy.data.materials.remove(item, do_unlink=True)
    for item in set(bpy.data.images) - original_images:
        bpy.data.images.remove(item, do_unlink=True)


def color_texture(result):
    return next(node.image for node in result.node_tree.nodes if node.type == "TEX_IMAGE")


@pytest.mark.parametrize("factor", [0, 0.3, 1])
def test_color_compensation(color_data, monkeypatch, factor):
    from anyimage import preferences
    from anyimage.common.color_space import srgb_to_linear_rgb

    monkeypatch.setattr(preferences, "addon_preferences", lambda: SimpleNamespace(color_compensation=factor))
    bpy.context.scene.view_settings.view_transform = "AgX"
    source = bpy.data.images.new("Source", width=2, height=1, alpha=True)
    source.pixels.foreach_set([1, .4, .8, .5, .6, .3, .1, 0])
    rgba = images.image_rgba(source)
    result = color_images.create_material_color_image(source)
    np.testing.assert_array_equal(images.image_rgba(source), rgba)
    assert result.packed_file
    if not factor:
        assert result.colorspace_settings.name == "sRGB" and result.file_format == "PNG"
        np.testing.assert_array_equal(images.image_rgba(result), rgba)
        return
    assert result.colorspace_settings.name == "Linear Rec.709"
    assert result.alpha_mode == "STRAIGHT" and result.file_format == "OPEN_EXR"
    header = bytes(result.packed_file.data)
    # The first EXR channel is A, followed by the 32-bit HALF type code (1).
    channels = header.index(b"chlist\0") + 11
    assert header[channels:channels + 6] == b"A\0\x01\0\0\0"
    reverse = color_images.decode_color_image(source, "AgX Base sRGB")
    expected = (1 - factor) * srgb_to_linear_rgb(rgba[..., :3]) + factor * reverse[..., :3]
    actual = color_images.linear_color_rgba(result)
    assert actual[0, 0, 0] > 1
    np.testing.assert_allclose(actual[0, 0, :3], expected[0, 0], rtol=.002)
    # Blender associates straight alpha in memory, including fully transparent pixels.
    raw = result.copy()
    raw.alpha_mode = "CHANNEL_PACKED"
    np.testing.assert_allclose(images.image_rgba(raw)[..., :3], expected, rtol=.002)
    np.testing.assert_allclose(actual[..., 3], rgba[..., 3], atol=.0005)


@pytest.mark.parametrize("kind", ["byte", "file", "packed", "dirty", "float"])
def test_material_pixels_survive_pack_and_library_reload(color_data, tmp_path, kind):
    expected = np.array([[[51, 102, 204, 64], [153, 76, 25, 0]]], dtype=np.uint8)
    if kind in {"file", "dirty"}:
        path = tmp_path / "source.png"
        Image.fromarray(expected).save(path)
        source = bpy.data.images.load(str(path), check_existing=False)
        if kind == "dirty":
            source.pixels.foreach_set((expected.astype(np.float32) / 255).ravel())
    else:
        source = bpy.data.images.new("Material pixels", width=2, height=1, alpha=True, float_buffer=kind == "float")
        source.alpha_mode = "PREMUL"
        source.pixels.foreach_set((expected.astype(np.float32) / 255).ravel())
        if kind == "packed":
            source.pack()
            source.reload()
    before = images.image_pixels(source)
    owner = bpy.data.objects.new("Color source owner", None)
    owner.empty_display_type = "IMAGE"
    owner.data = source
    result = color_images.create_material_color_image(source)
    np.testing.assert_array_equal(images.image_pixels(source), before)
    expected = images.image_pixels(result)
    selected = (result.colorspace_settings.name, result.alpha_mode)
    path = tmp_path / "material.blend"
    bpy.data.libraries.write(str(path), {result})
    with bpy.data.libraries.load(str(path)) as (available, loaded):
        loaded.images = available.images
    restored = loaded.images[0]
    assert (restored.colorspace_settings.name, restored.alpha_mode) == selected
    np.testing.assert_allclose(images.image_pixels(restored), expected, atol=1 / 255)
    edited = images.create_image_edit_result(restored, images.image_pixels(restored), (2, 1))
    assert edited.alpha_mode == selected[1]
    np.testing.assert_allclose(images.image_pixels(edited), expected, atol=1 / 255)


@pytest.mark.parametrize("with_normal", [False, True])
def test_material_configures_the_image_selected_by_its_caller(color_data, with_normal):
    source = bpy.data.images.new("Shared source", width=2, height=2, alpha=True)
    source.pixels.foreach_set(np.tile(np.array([0.2, 0.4, 0.8, 0.25], dtype=np.float32), 4))
    owner = bpy.data.objects.new("Shared Empty", None)
    owner.empty_display_type = "IMAGE"
    owner.data = source
    before = images.image_pixels(source)
    scene = bpy.context.scene
    scene.view_settings.view_transform = "AgX"
    data_textures = {}
    if with_normal:
        image = bpy.data.images.new("Normal", width=2, height=2, float_buffer=True)
        image.colorspace_settings.name = "Non-Color"
        data_textures["normal_image"] = image
    data_states = {
        key: (image.colorspace_settings.name, image.alpha_mode, images.image_pixels(image))
        for key, image in data_textures.items()
    }
    color = color_images.create_material_color_image(source, (0, 0, 2, 2), images.image_rgba(source))
    first = material.create_image_material(source, color, scene=scene, **data_textures)
    original_color = color_texture(first)
    assert original_color.colorspace_settings.name == "Linear Rec.709"
    assert original_color.alpha_mode == "STRAIGHT"
    before_repeat = images.image_pixels(original_color)
    second = material.create_image_material(source, original_color, scene=scene)
    new_color = color_texture(second)
    assert new_color == original_color
    np.testing.assert_array_equal(images.image_pixels(new_color), before_repeat)
    assert owner.data == source
    assert source.colorspace_settings.name == "sRGB"
    assert source.alpha_mode == "STRAIGHT"
    np.testing.assert_allclose(images.image_pixels(source), before, atol=1 / 255)
    for key, image in data_textures.items():
        space, alpha, pixels = data_states[key]
        assert image.colorspace_settings.name == space
        assert image.alpha_mode == alpha
        np.testing.assert_array_equal(images.image_pixels(image), pixels)


def test_aces_inverse_keeps_near_white_color_and_highlight_luminance(monkeypatch):
    from anyimage import preferences
    from anyimage.common.color_space import srgb_to_linear_rgb

    # Blender 5.2 inverse samples for a one-code magenta tint and a warm highlight.
    rgba = np.array([[[255, 254, 255, 128], [255, 250, 244, 255], [220, 219, 220, 0]]], np.float32) / 255
    inverse = rgba.copy()
    inverse[0, :, :3] = [[139.336, 34.672, 157.976], [37.392, 18.626, 4.562], [2.822, 2.658, 2.825]]
    processor = SimpleNamespace(applyRGBA=lambda pixels: np.copyto(pixels, inverse))
    monkeypatch.setattr(color_images, "_view_processor", lambda space: processor)
    monkeypatch.setattr(preferences, "addon_preferences", lambda: SimpleNamespace(color_compensation=1))
    scene = SimpleNamespace(view_settings=SimpleNamespace(view_transform="ACES 2.0"))
    result = color_images.compensated_rgba(rgba, scene)
    luma = np.array([.2126, .7152, .0722])
    np.testing.assert_allclose(result[..., :3] @ luma, inverse[..., :3] @ luma, rtol=1e-6)
    np.testing.assert_array_equal(result[..., 3], rgba[..., 3])
    np.testing.assert_array_equal(result[0, 2], inverse[0, 2])
    white, warm = result[0, :2, :3]
    source = srgb_to_linear_rgb(rgba[0, 0, :3])
    np.testing.assert_allclose(white / white.max(), source / source.max(), atol=1e-6)
    assert warm[0] > warm[1] > warm[2] and np.ptp(warm) < np.ptp(inverse[0, 1, :3])
    scene.view_settings.view_transform = "AgX"
    np.testing.assert_array_equal(color_images.compensated_rgba(rgba, scene), inverse)


def test_aces_shadow_preserves_luminance_and_distinct_colors():
    from anyimage.common.color_space import srgb_to_linear_rgb

    encoded = np.array([[[1, 0, 1], [2, 1, 9], [32, 31, 32]]], np.float32) / 255
    inverse = np.array([[[.012366, -.000797, .012954], [.01, .01, .03], [.04, .03, .04]]], np.float32)
    original = inverse.copy()
    color_images._restore_aces_shadow_color(inverse, srgb_to_linear_rgb(encoded), encoded)
    luma = np.array([.2126, .7152, .0722])
    np.testing.assert_allclose(inverse @ luma, original @ luma, atol=1e-8)
    assert np.ptp(inverse[0, 0]) < .0005
    np.testing.assert_array_equal(inverse[:, 1:], original[:, 1:])

@pytest.mark.parametrize("view,space", color_images.VIEW_TRANSFORM_COLOR_SPACES)
def test_block_compensation_matches_full_image(monkeypatch, view, space):
    from anyimage import preferences
    from anyimage.common.color_space import srgb_to_linear_rgb

    if color_images._view_processor(space) is None:
        pytest.skip(f"Blender does not provide {space}")
    scene = SimpleNamespace(view_settings=SimpleNamespace(view_transform=view))
    monkeypatch.setattr(preferences, "addon_preferences", lambda: SimpleNamespace(color_compensation=.3))
    rgba = np.random.default_rng(42).integers(0, 256, (133, 71, 4), dtype=np.uint8).astype(np.float32) / 255
    rgba = rgba[::-1, 1:]
    rgba[0, 0] = [1, 1, 1, 0]
    original = rgba.copy()
    inverse = color_images.decode_color_image(None, space, rgba)
    source = srgb_to_linear_rgb(rgba[..., :3])
    if space == "ACES 2.0 sRGB":
        color_images._restore_aces_shadow_color(inverse[..., :3], source, rgba[..., :3])
        color_images._restore_aces_highlight_color(inverse[..., :3], source, rgba[..., :3])
    expected = .3 * inverse[..., :3] + .7 * source
    actual = color_images.compensated_rgba(rgba, scene)
    np.testing.assert_array_equal(rgba, original)
    np.testing.assert_array_equal(actual[..., 3], rgba[..., 3])
    np.testing.assert_allclose(actual[..., :3], expected, rtol=.001, atol=.0001)
