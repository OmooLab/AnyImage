from types import SimpleNamespace
from unittest.mock import patch

import bpy
import numpy as np
import pytest

from anyimage.operators.remove_background import BackgroundInput
from anyimage.common.hdr_image import save_hdr_image
from anyimage.common.image import image_pixels, image_content_state, image_rgba, restore_image_content
from anyimage.common.image_input import cleanup_image_input
from anyimage.common.image_target import ImageEditTarget
from anyimage.common import image as images
from tests.support.image_texture import hdr_texture, texture, texture_context


def test_hdr_recognition_has_straight_color_and_source_opacity(hdr_texture):
    source = hdr_texture.image
    rgba = np.array([[[1, 1, 1, .5], [2, 2, 2, 1]]], dtype=np.float32)
    snapshot = BackgroundInput.prepare(source, rgba)
    try:
        preview = np.load(snapshot.path)
        np.testing.assert_array_equal(preview, [[[213, 213, 213, 128], [213, 213, 213, 255]]])
    finally:
        cleanup_image_input(snapshot.path)


def test_failed_hdr_undo_preserves_pixels_with_unused_alpha(hdr_texture, tmp_path):
    from anyimage.common import image_target as background_image

    image = hdr_texture.image
    image.alpha_mode = "NONE"
    original = image_pixels(image)
    original[3::4] = 0.25
    image.pixels.foreach_set(original)
    target, rgba = ImageEditTarget.capture(texture_context(hdr_texture))
    snapshot = BackgroundInput.prepare(image, rgba)
    path = tmp_path / "alpha.npy"
    np.save(path, np.ones((3, 4), np.float32)[None])
    try:
        with patch.object(background_image, "bpy", SimpleNamespace(
            data=bpy.data, ops=SimpleNamespace(ed=SimpleNamespace(undo_push=lambda **_: {"CANCELLED"})),
        )), pytest.raises(RuntimeError, match="Undo"):
            snapshot.apply(target, path, prepare_undo=True)
        assert image.alpha_mode == "NONE"
        np.testing.assert_array_equal(image_pixels(image), original)
    finally:
        cleanup_image_input(snapshot.path)


def test_queued_hdr_results_follow_successful_target_replacements(hdr_texture, tmp_path):
    from anyimage.common import image_target as background_image

    first_target, rgba = ImageEditTarget.capture(texture_context(hdr_texture))
    first = BackgroundInput.prepare(first_target.image, rgba)
    second_target, rgba = ImageEditTarget.capture(texture_context(hdr_texture))
    second = BackgroundInput.prepare(second_target.image, rgba)
    assert first_target is second_target
    before = image_rgba(first_target.image).copy()
    path = tmp_path / "alpha.npy"
    try:
        np.save(path, np.full(before.shape[:2], 0.2, np.float32)[None])
        first.apply(first_target, path)
        previous_result = image_rgba(first_target.image).copy()
        first_target.image.pixels.foreach_set(np.flipud(previous_result).ravel())
        first_target.image.update()
        assert first_target.image.is_dirty
        undo_baselines = []

        def push_undo(**_kwargs):
            undo_baselines.append(image_rgba(first_target.image).copy())
            return {"FINISHED"}

        np.save(path, np.full(before.shape[:2], 0.7, np.float32)[None])
        with patch.object(background_image, "bpy", SimpleNamespace(
            data=bpy.data, ops=SimpleNamespace(ed=SimpleNamespace(undo_push=push_undo)),
        )):
            result = second.apply(second_target, path, prepare_undo=True)
        assert len(undo_baselines) == 1
        np.testing.assert_array_equal(undo_baselines[0], previous_result)
        np.testing.assert_array_equal(image_rgba(result)[..., :3], before[..., :3] * np.float32(0.7))
        np.testing.assert_allclose(image_rgba(result)[..., 3], before[..., 3] * 0.7, atol=1e-7)
    finally:
        cleanup_image_input(first.path)
        cleanup_image_input(second.path)


@pytest.mark.parametrize("source_kind,owner_kind,shared", [
    ("generated", "texture", False), ("file", "texture", True),
    ("packed", "empty", False), ("dirty", "empty", True),
])
def test_hdr_commit_keeps_float_pixels_and_transaction(hdr_texture, tmp_path, source_kind, owner_kind, shared):
    texture = hdr_texture
    source = texture.image
    rgba = image_rgba(source).copy()
    if source_kind != "generated":
        path = tmp_path / "source.exr"
        save_hdr_image(rgba, path)
        source = bpy.data.images.load(str(path), check_existing=False)
        texture.image = source
        if source_kind == "packed":
            source.pack()
        if source_kind == "dirty":
            rgba[1, 1, 0] = 19
            source.pixels.foreach_set(np.flipud(rgba).ravel())
    source.use_fake_user = True
    if owner_kind == "empty":
        owner = bpy.data.objects.new("HDR Empty", None)
        owner.empty_display_type = "IMAGE"
        owner.data = source
        bpy.context.scene.collection.objects.link(owner)
        texture.image = None
        context = SimpleNamespace(object=owner, space_data=None)
    else:
        owner = texture
        context = texture_context(texture)
    if shared:
        other = texture.id_data.nodes.new("ShaderNodeTexImage")
        other.image = source
    target, captured_rgba = ImageEditTarget.capture(context)
    snapshot = BackgroundInput.prepare(source, captured_rgba)
    original_state = image_content_state(source)
    alpha = np.linspace(0.03, 0.91, 12, dtype=np.float32).reshape(3, 4)
    alpha_path = tmp_path / "alpha.npy"
    np.save(alpha_path, alpha[None])
    try:
        preview = np.load(snapshot.path)
        assert preview.shape == (3, 4, 4)
        assert preview[0, 0, :3].max() == 0
        result = snapshot.apply(target, alpha_path)
        expected = rgba.copy()
        expected *= alpha[..., None]
        assert result.is_float and result.packed_file and result.alpha_mode == original_state["alpha_mode"]
        np.testing.assert_allclose(image_rgba(result), expected, atol=1e-7)
        assert (result == source) == (not shared)
        if shared:
            np.testing.assert_array_equal(image_rgba(other.image), rgba)
        else:
            assert result.use_fake_user
        # The encoded result restores the same ID and floats after a source-state restore.
        result_state = image_content_state(result)
        restore_image_content(result, original_state)
        np.testing.assert_allclose(image_rgba(result), rgba, atol=1e-7)
        restore_image_content(result, result_state)
        np.testing.assert_allclose(image_rgba(result), expected, atol=1e-7)
        blend_path = tmp_path / "roundtrip.blend"
        result_name = result.name
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
        bpy.ops.wm.open_mainfile(filepath=str(blend_path))
        restored = bpy.data.images[result_name]
        assert restored.is_float and restored.packed_file
        np.testing.assert_allclose(image_rgba(restored), expected, atol=1e-7)
    finally:
        cleanup_image_input(snapshot.path)


@pytest.mark.parametrize("invalid", ["shape", "dtype", "nan", "range", "corrupt", "source", "colorspace", "binding"])
def test_hdr_rejects_invalid_result_and_source_changes(hdr_texture, tmp_path, invalid):
    target, rgba = ImageEditTarget.capture(texture_context(hdr_texture))
    snapshot = BackgroundInput.prepare(target.image, rgba)
    alpha = np.ones((3, 4), np.float32)
    if invalid == "shape": alpha = alpha[:1]
    if invalid == "dtype": alpha = alpha.astype(np.float64)
    if invalid == "nan": alpha[0, 0] = np.nan
    if invalid == "range": alpha[0, 0] = 2
    path = tmp_path / "alpha.npy"
    np.save(path, alpha[None])
    if invalid == "corrupt": path.write_bytes(b"broken")
    if invalid == "source": target.image.pixels[4] = 20
    if invalid == "colorspace": target.image.colorspace_settings.name = "ACEScg"
    if invalid == "binding": hdr_texture.image = bpy.data.images.new("Other", width=1, height=1)
    before = image_rgba(hdr_texture.image).copy()
    count = len(bpy.data.images)
    try:
        if invalid in {"source", "colorspace"}:
            result = snapshot.apply(target, path)
            if invalid == "colorspace":
                assert result.colorspace_settings.name == "ACEScg"
                result.colorspace_settings.name = snapshot.image_format.color_space
            np.testing.assert_array_equal(image_rgba(result)[..., :3], rgba[..., :3])
            return
        with pytest.raises(RuntimeError):
            snapshot.apply(target, path)
        np.testing.assert_array_equal(image_rgba(hdr_texture.image), before)
        assert len(bpy.data.images) == count
    finally:
        cleanup_image_input(snapshot.path)


def test_hdr_preview_is_fixed_and_preserves_source(hdr_texture):
    image = hdr_texture.image
    before = image_rgba(image).copy()
    first = BackgroundInput.prepare(image, image_rgba(image))
    bpy.context.scene.view_settings.view_transform = "Standard"
    bpy.context.scene.view_settings.exposure = 7
    second = BackgroundInput.prepare(image, image_rgba(image))
    try:
        np.testing.assert_array_equal(np.load(first.path), np.load(second.path))
        np.testing.assert_array_equal(image_rgba(image), before)
    finally:
        cleanup_image_input(first.path)
        cleanup_image_input(second.path)


def test_hdr_export_failure_releases_blender_resources(hdr_texture, tmp_path):
    images, scenes = len(bpy.data.images), len(bpy.data.scenes)
    blocked = tmp_path / "file"
    blocked.write_bytes(b"not a directory")
    with pytest.raises(RuntimeError):
        save_hdr_image(image_rgba(hdr_texture.image), blocked / "output.exr")
    assert (len(bpy.data.images), len(bpy.data.scenes)) == (images, scenes)


def test_straight_exr_only_changes_alpha(hdr_texture, tmp_path):
    path = tmp_path / "straight.exr"
    encoded = image_rgba(hdr_texture.image).copy()
    save_hdr_image(encoded, path)
    source = bpy.data.images.load(str(path), check_existing=False)
    source.alpha_mode = "STRAIGHT"
    hdr_texture.image = source
    before = image_rgba(source).copy()
    np.testing.assert_allclose(before[..., :3], encoded[..., :3] * encoded[..., 3:4], atol=1e-7)
    snapshot = BackgroundInput.prepare(source, image_rgba(source))
    alpha_path = tmp_path / "alpha.npy"
    np.save(alpha_path, np.full((3, 4), 0.3, np.float32)[None])
    try:
        result = snapshot.apply(ImageEditTarget.capture(texture_context(hdr_texture))[0], alpha_path)
        rgba = image_rgba(result)
        np.testing.assert_array_equal(rgba[..., :3], before[..., :3] * np.float32(0.3))
        np.testing.assert_allclose(rgba[..., 3], before[..., 3] * 0.3, atol=1e-7)
    finally:
        cleanup_image_input(snapshot.path)


def test_hdr_failed_commit_restores_unsaved_source(hdr_texture, tmp_path):
    target, rgba = ImageEditTarget.capture(texture_context(hdr_texture))
    snapshot = BackgroundInput.prepare(target.image, rgba)
    before = image_rgba(target.image).copy()
    original_source = target.image.source
    alpha_path = tmp_path / "alpha.npy"
    np.save(alpha_path, np.full((3, 4), 0.3, np.float32)[None])
    restore = images.restore_image_content

    def fail_after_write(image, state):
        restore(image, state)
        if state["source"] != original_source:
            raise RuntimeError("Commit failed")

    count = len(bpy.data.images)
    try:
        with patch.object(images, "restore_image_content", side_effect=fail_after_write):
            with pytest.raises(RuntimeError, match="Commit failed"):
                snapshot.apply(target, alpha_path, prepare_undo=True)
        np.testing.assert_array_equal(image_rgba(target.image), before)
        assert target.image.source == original_source
        assert len(bpy.data.images) == count
    finally:
        cleanup_image_input(snapshot.path)
