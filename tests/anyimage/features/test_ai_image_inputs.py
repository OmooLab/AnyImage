import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np
import pytest
from PIL import Image

from anyimage.common import ai
from anyimage.common.image import image_rgba
from anyimage.common.image_input import limited_image_size, prepare_ai_input
from anyimage.common.image_target import ImageEditTarget
from anyimage.features import upscale
from anyimage.features import to_depth_plane
from anyimage.features import remove_bg as background
from anyimage.runtime import runtime
from tests.support.image_texture import capture_frame, image_job_state, next_call, resume_job, texture, texture_context


def test_ai_input_limit_preserves_aspect_and_never_enlarges():
    assert limited_image_size((100, 80), 256) == (100, 80)
    assert limited_image_size((1000, 333), 256) == (256, 85)
    assert limited_image_size((1, 2000), 256) == (1, 256)
    with pytest.raises(ValueError, match="dimensions"):
        limited_image_size((0, 2), 256)
    with pytest.raises(ValueError, match="Maximum AI Input Size"):
        limited_image_size((10, 2), 8193)


@pytest.mark.parametrize("width,height", [(18, 14), (18, 1), (1, 18)])
def test_ai_resize_preserves_flipped_crop_colors_and_nearest_alpha(tmp_path, width, height):
    rgba = np.zeros((height + 2, width + 2, 4), np.float32)[::-1]
    crop = rgba[1:-1, 1:-1]
    crop[..., 0] = .75
    crop[..., 1] = np.arange(width) / width
    crop[..., 2] = np.arange(height)[:, None] / height
    crop[..., 3] = np.random.default_rng(17).integers(0, 2, size=(height, width))
    path = prepare_ai_input(
        SimpleNamespace(is_float=False), rgba, path=tmp_path / "input.npy",
        bounds=(1, 1, width + 1, height + 1), max_input_size=9,
    )
    pixels = np.load(path)
    size = max(1, width // 2), max(1, height // 2)
    for index in range(3):
        expected = Image.fromarray(crop[..., index]).resize(size, Image.Resampling.LANCZOS)
        np.testing.assert_allclose(pixels[..., index], np.asarray(expected), atol=1 / 255)
    alpha = Image.fromarray(crop[..., 3]).resize(size, Image.Resampling.NEAREST)
    np.testing.assert_array_equal(pixels[..., 3], np.asarray(alpha))


@pytest.mark.parametrize("space", ["sRGB", "Linear Rec.709", "Display P3", "Non-Color", "AgX Base sRGB"])
def test_three_jobs_submit_the_same_half_transparent_color(texture, monkeypatch, space):
    image = texture.image
    image.colorspace_settings.name = space
    image.alpha_mode = "STRAIGHT"
    image.pixels.foreach_set(np.tile(np.array([.5, .25, .1, .5], np.float32), 12))
    context = texture_context(texture)
    for module in (background, upscale):
        monkeypatch.setattr(module, "model_job_parameters", lambda _: {})
    context.area = None
    context.object = SimpleNamespace(type="EMPTY", empty_display_type="IMAGE", data=image)
    monkeypatch.setattr(ai, "validate_conversion", lambda *_: None)
    monkeypatch.setattr(ai, "geometry_job_parameters", lambda _: {})
    snapshots = []
    for operation in (background.RemoveBg, upscale.Upscale, to_depth_plane.ToDepthPlane):
        job = image_job_state(operation)
        job.bind(context)
        steps = job.run()
        try:
            request = next_call(steps).parameters
            path = request["input"] if operation is to_depth_plane.ToDepthPlane else request["inputs"][0]
            snapshots.append(np.load(path))
            np.testing.assert_array_equal(snapshots[-1][0, 0], (128, 64, 26, 128))
        finally:
            steps.close()
        assert not Path(path).exists()
    for snapshot in snapshots[1:]:
        np.testing.assert_array_equal(snapshot, snapshots[0])


def test_inverse_material_edits_roundtrip_source_samples(texture, tmp_path, monkeypatch):
    image = texture.image
    image.colorspace_settings.name = "AgX Base sRGB"
    image.alpha_mode = "STRAIGHT"
    swatches = np.array([[34, 20, 80, 0], [96, 96, 96, 128], [245, 172, 36, 255], [255, 255, 255, 255]], np.uint8)
    original = np.tile(swatches, (3, 1, 1))
    image.pixels.foreach_set((original[::-1].astype(np.float32) / 255).ravel())
    context = texture_context(texture)
    state = image_job_state(upscale.Upscale)
    monkeypatch.setattr(upscale, "model_job_parameters", lambda model: {"model": model})
    try:
        state.bind(context)
        steps = state.run()
        request = next_call(steps).parameters
        submitted = np.load(request["inputs"][0])
        np.testing.assert_array_equal(submitted, original)
        doubled = submitted.repeat(2, axis=0).repeat(2, axis=1)
        output = tmp_path / "upscale.npy"
        np.save(output, doubled[None])
        list(resume_job(steps, SimpleNamespace(file=lambda key: output)))
    finally:
        steps.close()
    image.reload()
    assert image.colorspace_settings.name == "AgX Base sRGB" and image.alpha_mode == "STRAIGHT"
    np.testing.assert_array_equal(np.rint(image_rgba(image) * 255), doubled)

    target, rgba = capture_frame(context)
    snapshot = background.BackgroundInput.prepare(image, rgba, path=tmp_path / "input.npy")
    mask = np.ones(rgba.shape[:2], np.float32)
    mask[:, 2:5] = 0
    alpha_path = tmp_path / "mask.npy"
    np.save(alpha_path, mask[None])
    snapshot.apply(target, alpha_path)
    image.reload()
    assert image.colorspace_settings.name == "AgX Base sRGB" and image.alpha_mode == "STRAIGHT"
    doubled[..., 3] *= mask.astype(np.uint8)
    np.testing.assert_array_equal(np.rint(image_rgba(image) * 255), doubled)


@pytest.mark.parametrize("module", [upscale, background], ids=["upscale", "remove_bg"])
@pytest.mark.parametrize("edit_in_blender", [False, True], ids=["cached", "unsaved"])
def test_job_submits_visible_pixels_after_external_overwrite(module, tmp_path, monkeypatch, edit_in_blender):
    source = tmp_path / "original.tiff"
    Image.new("RGB", (16, 16), (32, 64, 128)).save(source)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    image = bpy.data.images.load(str(source), check_existing=False)
    assert tuple(image.size) == (16, 16)
    expected = (32, 64, 128, 255)
    if edit_in_blender:
        expected = (64, 128, 32, 128)
        image.pixels.foreach_set(np.tile(np.array(expected, np.float32) / 255, 16 * 16))
        image.update()
    Image.new("RGB", (8, 4), (0, 0, 255)).save(source)
    owner = bpy.data.objects.new("Image to edit", None)
    owner.empty_display_type = "IMAGE"
    owner.data = image
    bpy.context.collection.objects.link(owner)
    bpy.context.view_layer.objects.active = owner
    monkeypatch.setattr(runtime, "can_submit", lambda: True)
    monkeypatch.setattr(ai, "require_environment", lambda: None)
    monkeypatch.setattr(ai, "require_model", lambda _model: None)
    submitted = []

    def submit(name, parameters):
        path = Path(parameters["inputs"][0])
        snapshot = np.load(path)
        assert path.suffix == ".npy" and snapshot.shape == (16, 16, 4)
        np.testing.assert_array_equal(snapshot[0, 0], expected)
        submitted.append(path)
        raise RuntimeError("End of submission check")

    cls = upscale.Upscale if module is upscale else background.RemoveBg
    monkeypatch.setattr(runtime, "call", submit)
    bpy.utils.register_class(cls)
    try:
        action = getattr(bpy.ops.anyimage, cls.bl_idname.split(".")[1])
        with pytest.raises(RuntimeError, match="End of submission check"):
            action()
        assert len(submitted) == 1 and not submitted[0].parent.exists()
        with Image.open(source) as disk:
            assert disk.size == (8, 4) and disk.getpixel((0, 0)) == (0, 0, 255)
    finally:
        bpy.utils.unregister_class(cls)
        bpy.data.objects.remove(owner, do_unlink=True)
        bpy.data.images.remove(image)


@pytest.mark.parametrize("operation", [background.RemoveBg, upscale.Upscale])
def test_missing_model_stops_before_image_capture(operation, monkeypatch):
    from unittest.mock import Mock

    bind = Mock()
    monkeypatch.setattr(ImageEditTarget, "bind", bind)
    monkeypatch.setattr(ai, "require_environment", lambda: None)
    monkeypatch.setattr(ai, "require_model", Mock(side_effect=RuntimeError("Download model first")))
    with pytest.raises(RuntimeError, match="Download model first"):
        image_job_state(operation).bind(bpy.context)
    bind.assert_not_called()


@pytest.mark.parametrize("space,gray", [("sRGB", 128), ("Linear Rec.709", 128), ("AgX Base sRGB", 128)])
def test_upscale_preserves_16bit_sdr_and_checks_hdr_edit_space(tmp_path, monkeypatch, space, gray):

    path = tmp_path / "gray16.png"
    levels = np.full((4, 4), 128 * 257, np.uint16)
    levels[:, 1] = 65535
    Image.fromarray(levels).save(path)
    image = bpy.data.images.load(str(path))
    image.colorspace_settings.name = space
    owner = bpy.data.objects.new("16-bit source", None)
    owner.empty_display_type = "IMAGE"
    owner.data = image
    bpy.context.collection.objects.link(owner)
    bpy.context.view_layer.objects.active = owner
    monkeypatch.setattr(runtime, "can_submit", lambda: True)
    monkeypatch.setattr(upscale, "model_job_parameters", lambda model: {"model": model})
    operation = image_job_state(upscale.Upscale)
    try:
        assert image.is_float and upscale.Upscale.poll(bpy.context)
        operation.bind(bpy.context)
        steps = operation.run()
        parameters = next_call(steps).parameters
        snapshot = np.load(parameters["inputs"][0])
        assert snapshot.dtype == np.uint8
        np.testing.assert_array_equal(snapshot[0, 0], (gray, gray, gray, 255))
        np.testing.assert_array_equal(snapshot[0, 1], (255, 255, 255, 255))
        doubled = snapshot.repeat(2, axis=0).repeat(2, axis=1)
        output = tmp_path / "upscale.npy"
        np.save(output, doubled[None])
        list(resume_job(steps, SimpleNamespace(file=lambda key: output)))
        image.reload()
        assert image.is_float and image.colorspace_settings.name == space
        operation.bind(bpy.context)
        steps = operation.run()
        again = next_call(steps).parameters
        np.testing.assert_array_equal(np.load(again["inputs"][0]), doubled)
        image.pixels[0] = 2
        image.update()
        steps.close()
        operation.bind(bpy.context)
        steps = operation.run()
        if space == "Linear Rec.709":
            assert np.load(next_call(steps).parameters["inputs"][0]).dtype == np.float32
        else:
            with pytest.raises(ValueError, match="HDR upscale requires"):
                next_call(steps).parameters
    finally:
        steps.close()
        bpy.data.objects.remove(owner, do_unlink=True)
        bpy.data.images.remove(image)


def test_remove_bg_keeps_16bit_inverse_source_samples(texture, tmp_path):
    from anyimage.common.color_image import save_float_png

    rgba = np.array([[[.18, .45, .83, .5], [.9, .4, .2, 1]]], np.float32)
    path = tmp_path / "source16.png"
    save_float_png(rgba, path)
    image = bpy.data.images.load(str(path))
    image.colorspace_settings.name = "AgX Base sRGB"
    image.alpha_mode = "STRAIGHT"
    texture.image = image
    target, pixels = capture_frame(texture_context(texture))
    snapshot = background.BackgroundInput.prepare(image, pixels, path=tmp_path / "input.npy")
    np.testing.assert_allclose(snapshot.rgba, rgba, atol=3e-5)
    np.testing.assert_array_equal(np.load(snapshot.path), (snapshot.rgba * 255 + .5).astype(np.uint8))
    mask = np.array([[.5, .75]], np.float32)
    alpha_path = tmp_path / "mask.npy"
    np.save(alpha_path, mask[None])
    result = snapshot.apply(target, alpha_path)
    result.reload()
    assert result.is_float and result.file_format == "PNG"
    assert result.alpha_mode == "STRAIGHT" and result.colorspace_settings.name == "AgX Base sRGB"
    result.colorspace_settings.name = "Non-Color"
    rgba[..., 3] *= mask
    np.testing.assert_allclose(image_rgba(result), rgba, atol=3e-5)


@pytest.mark.parametrize("kind", ["external", "packed", "generated"])
def test_upscale_accepts_only_linear_rec709_hdr(tmp_path, monkeypatch, kind):
    from anyimage.common.hdr_image import save_hdr_image

    if kind == "generated":
        image = bpy.data.images.new("HDR", width=4, height=4, float_buffer=True)
    else:
        path = tmp_path / "highlights.exr"
        save_hdr_image(np.full((4, 4, 4), [4, 2, 1, 1], np.float32), path)
        image = bpy.data.images.load(str(path), check_existing=False)
        if kind == "packed":
            image.pack()
    owner = bpy.data.objects.new("HDR to edit", None)
    owner.empty_display_type = "IMAGE"
    owner.data = image
    bpy.context.collection.objects.link(owner)
    bpy.context.view_layer.objects.active = owner
    monkeypatch.setattr(runtime, "can_submit", lambda: True)
    bpy.utils.register_class(upscale.Upscale)
    try:
        assert bpy.ops.anyimage.upscale.poll()
        image.colorspace_settings.name = "Non-Color"
        assert not bpy.ops.anyimage.upscale.poll()
        image.colorspace_settings.name = "Linear Rec.709"
        assert background.RemoveBg.poll(bpy.context)
    finally:
        bpy.utils.unregister_class(upscale.Upscale)
        bpy.data.objects.remove(owner, do_unlink=True)
        bpy.data.images.remove(image)


@pytest.mark.parametrize("mode", ["PREMUL", "STRAIGHT"])
def test_linear_upscale_restores_signed_colors_and_alpha(tmp_path, monkeypatch, mode):
    from anyimage.common.hdr_image import save_hdr_image, source_encoded_rgba
    from anyimage.common.color_space import linear_rgb_to_srgb

    path = tmp_path / "signed.exr"
    rgba = np.array([[[4, .12345, -.25, .5], [.04, 2, 1, 1]]], np.float32)
    stored = rgba.copy()
    if mode == "PREMUL":
        stored[..., :3] *= stored[..., 3:4]
    save_hdr_image(stored, path)
    image = bpy.data.images.load(str(path), check_existing=False)
    image.alpha_mode = mode
    image.pack()
    owner = bpy.data.objects.new("Linear source", None)
    owner.empty_display_type = "IMAGE"
    owner.data = image
    bpy.context.collection.objects.link(owner)
    monkeypatch.setattr(upscale, "model_job_parameters", lambda model: {"model": model})
    state = image_job_state(upscale.Upscale)
    try:
        state.bind(SimpleNamespace(object=owner, scene=bpy.context.scene))
        steps = state.run()
        request = next_call(steps).parameters
        assert "linear_hdr" not in request
        encoded = np.load(request["inputs"][0])
        np.testing.assert_allclose(encoded[..., :3], linear_rgb_to_srgb((rgba[..., :3] + .25) / 4.25))
        np.testing.assert_array_equal(encoded[..., 3], rgba[..., 3])
        output = tmp_path / "upscale.npy"
        np.save(output, encoded.repeat(2, 0).repeat(2, 1)[None])
        list(resume_job(steps, SimpleNamespace(file=lambda key: output)))
        assert not Path(request["inputs"][0]).exists()
        image.reload()
        assert image.is_float and image.packed_file and image.file_format == "OPEN_EXR"
        assert image.colorspace_settings.name == "Linear Rec.709" and image.alpha_mode == mode
        actual = source_encoded_rgba(image, image_rgba(image))
        np.testing.assert_allclose(actual, rgba.repeat(2, 0).repeat(2, 1), atol=2e-6)
    finally:
        steps.close()
        bpy.data.objects.remove(owner, do_unlink=True)
        bpy.data.images.remove(image)
