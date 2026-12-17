"""Exercise image-space editing without an active viewport or selection."""

import bpy
import numpy as np
import pytest
from mathutils import Matrix
from PIL import Image

import anyimage
from anyimage import frame, mask, rectify
from anyimage.common.image import image_rgba, set_playback


def image_empty(name):
    image = bpy.data.images.new(name, width=12, height=8, alpha=True)
    pixels = np.ones((8, 12, 4), dtype=np.float32)
    pixels[:, :, 0] = np.arange(8)[:, None] / 8
    pixels[:, :, 1] = np.arange(12) / 12
    image.pixels.foreach_set(pixels[::-1].ravel())
    image.update()
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_type = "IMAGE"
    obj.empty_display_size = 12
    obj.data = image
    bpy.context.collection.objects.link(obj)
    return obj


@pytest.fixture
def source():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    obj = image_empty("Source")
    other = image_empty("Active")
    bpy.context.view_layer.objects.active = other
    other.select_set(True)
    try:
        yield obj
        assert bpy.context.object.name == "Active"
        assert not anyimage.runtime.jobs
    finally:
        anyimage.runtime.disable()
        bpy.ops.wm.read_factory_settings(use_empty=True)


def test_mask_uses_polygon_and_scene_mode(source):
    bpy.utils.register_class(anyimage.Settings)
    bpy.types.Scene.anyimage_settings = bpy.props.PointerProperty(type=anyimage.Settings)
    try:
        settings = bpy.context.scene.anyimage_settings
        settings.mask_mode = "SUBTRACT"
        polygon = [(0, 0), (6, 0), (6, 5), (0, 5)]
        shared = source.copy()
        bpy.context.collection.objects.link(shared)
        original = image_rgba(source.data)
        assert mask(source, polygon) == source
        result = image_rgba(source.data)
        assert result[0, 0, 3] == 0 and result[-1, -1, 3] == 1
        np.testing.assert_array_equal(result[..., :3], original[..., :3])
        np.testing.assert_array_equal(image_rgba(shared.data), original)
    finally:
        del bpy.types.Scene.anyimage_settings
        bpy.utils.unregister_class(anyimage.Settings)


@pytest.mark.parametrize("alpha_mode", ["NONE", "CHANNEL_PACKED"])
def test_mask_enables_transparency(source, alpha_mode):
    source.data.alpha_mode = alpha_mode
    source.use_empty_image_alpha = False
    mask(source, [(0, 0), (6, 0), (6, 8), (0, 8)], mode="SET")
    assert source.use_empty_image_alpha and source.data.alpha_mode == "STRAIGHT"
    alpha = image_rgba(source.data)[..., 3]
    assert alpha[4, 2] == 1 and alpha[4, 10] == 0


def test_zero_strength_color_match_leaves_texture_untouched(source):
    material = bpy.data.materials.new("Match")
    material.use_nodes = True
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = source.data
    assert anyimage.match_color_reference(node, color=0, lightness=0).wait() == node
    assert node.image == source.data and "anyimage_identity" not in node


def test_rectify_orders_unordered_corners_and_estimates_aspect(source):
    original = image_rgba(source.data)
    points = [(10, 5), (2, 1), (2, 5), (10, 1)]
    assert rectify(source, points) == source
    np.testing.assert_allclose(image_rgba(source.data), original[1:5, 2:10], atol=1/255)
    assert source.empty_display_size == pytest.approx(8)
    assert rectify(source, [(0, 0), (7, 0), (8, 4), (1, 4)], aspect_ratio=1) == source
    assert source.data.size[0] == source.data.size[1]


def test_frame_crops_in_source_space_and_preserves_world_alignment(source):
    original = image_rgba(source.data)
    source.empty_image_offset = (0, 0)
    matrix = Matrix.Translation((3, 2, 1)) @ Matrix.Rotation(.5, 4, 'X')
    source.matrix_world = matrix
    job = frame(source, (2, 1, 8, 5))
    assert job.done and job.result == source
    np.testing.assert_allclose(image_rgba(source.data), original[1:5, 2:8], atol=1/255)
    np.testing.assert_allclose(source.matrix_world, matrix @ Matrix.Translation((5, 5, 0)), atol=1e-6)
    assert source.empty_display_size == pytest.approx(6)


def test_frame_projects_only_explicit_layers_and_supports_undo(source):
    layer = image_empty("Layer")
    layer.location = (6, 0, .25)
    original = image_rgba(source.data)
    bpy.ops.ed.undo_push(message="Before Frame")
    assert frame(source, layers=[layer]).wait() == source
    assert "Layer" not in bpy.data.objects
    np.testing.assert_allclose(image_rgba(source.data), np.tile(original[:, :6], (1, 2, 1)), atol=1/255)
    assert bpy.ops.ed.undo() == {"FINISHED"}
    for name in ("Layer", "Source"):
        np.testing.assert_array_equal(image_rgba(bpy.data.objects[name].data), original)


def test_frame_failed_undo_snapshot_restores_dirty_sources(source):
    from unittest.mock import patch
    from anyimage.common import image_target

    layer = image_empty("Layer")
    before = image_rgba(source.data)
    with patch.object(image_target, "bpy") as blender:
        blender.ops.ed.undo_push.return_value = {"CANCELLED"}
        with pytest.raises(RuntimeError, match="preserve"):
            image_target.prepare_image_undo(source.data, layer.data)
        blender.ops.ed.undo_push.assert_called_once()
    for obj in (source, layer):
        assert obj.data.source == "GENERATED" and not obj.data.packed_file
        np.testing.assert_array_equal(image_rgba(obj.data), before)


@pytest.fixture
def sequence(source, tmp_path):
    for index, color in enumerate(("red", "blue"), 1):
        Image.new("RGBA", (12, 8), color).save(tmp_path / f"clip.{index:04}.png")
    source.data = bpy.data.images.load(str(tmp_path / "clip.0001.png"))
    source.data.source = "SEQUENCE"
    set_playback(source, (1, 0, 2, False))
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_path / "test.blend"))
    return source


def test_frame_returns_sequence_owner_after_writing_all_frames(sequence, tmp_path):
    job = frame(sequence, (0, 0, 8, 4))
    assert not job.done and job.wait() == sequence
    assert sequence.data.source == "SEQUENCE"
    paths = sorted((tmp_path / "AnyImage/clip_frame").glob("*.png"))
    assert len(paths) == 2
    with Image.open(paths[1]) as second:
        assert second.size == (8, 4) and second.getpixel((4, 2)) == (0, 0, 255, 255)


@pytest.mark.parametrize("edit", [mask, rectify])
def test_edit_rejects_invalid_source(edit):
    with pytest.raises(ValueError, match="Image Empty"):
        edit(None, [(0, 0), (6, 0), (6, 4), (0, 4)])


def test_frame_rejects_rebound_sequence(sequence):
    job = frame(sequence)
    sequence.data = bpy.data.images.new("Replacement", width=5, height=6)
    with pytest.raises(RuntimeError, match="changed during Frame"):
        job.wait()
    assert sequence.data.name == "Replacement"


def test_invalid_frame_preserves_layers(source):
    layer = image_empty("Layer")
    original = source.data
    with pytest.raises(RuntimeError, match="Image Empties"):
        frame(None).wait()
    with pytest.raises(RuntimeError, match="overlap"):
        frame(source, (20, 20, 40, 40), layers=[layer]).wait()
    with pytest.raises(RuntimeError, match="distinct"):
        frame(source, layers=[source]).wait()
    assert source.data == original and "Layer" in bpy.data.objects


def test_cancelled_frame_preserves_sequence_and_layers(sequence):
    layer = image_empty("Layer")
    original = sequence.data
    job = frame(sequence, layers=[layer])
    job.cancel()
    with pytest.raises(RuntimeError, match="cancelled"):
        job.wait()
    assert sequence.data == original and "Layer" in bpy.data.objects


def test_frame_rejects_layers_from_another_scene(source):
    layer = image_empty("Layer")
    scene = bpy.data.scenes.new("Other")
    scene.collection.objects.link(layer)
    bpy.context.collection.objects.unlink(layer)
    original = source.data
    with pytest.raises(RuntimeError, match="scene"):
        frame(source, layers=[layer]).wait()
    assert source.data == original and scene.objects.get("Layer") == layer


@pytest.mark.parametrize("shared", ["active", "layer"])
def test_frame_preserves_objects_shared_between_scenes(source, shared):
    layer = image_empty("Layer")
    original = source.data
    other = bpy.data.scenes.new("Other")
    other.collection.objects.link(source if shared == "active" else layer)
    with pytest.raises(RuntimeError, match="Make a copy"):
        frame(source, layers=[layer]).wait()
    assert source.data == original and bpy.context.scene.objects.get("Layer") == layer


def test_frame_rechecks_shared_layer_before_removal(sequence, tmp_path):
    layer = image_empty("Layer")
    original = sequence.data
    job = frame(sequence, layers=[layer])
    bpy.data.scenes.new("Other").collection.objects.link(layer)
    with pytest.raises(RuntimeError, match="Make a copy"):
        job.wait()
    assert sequence.data == original and len(layer.users_scene) == 2
    assert not (tmp_path / "AnyImage/clip_frame").exists()
