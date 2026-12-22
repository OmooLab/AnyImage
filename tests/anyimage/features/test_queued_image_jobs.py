"""Verify queued edits bind their targets before their turn to read pixels."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import bpy
import numpy as np
import pytest
from PIL import Image

from anyimage.features import remove_bg, upscale
from anyimage.common.image import assign_owner_image, image_rgba, owner_image
from anyimage.common.image_input import prepare_ai_input
from anyimage.runtime import runtime
from tests.support.image_texture import image_job_state, texture, texture_context, write_result


@pytest.mark.parametrize("container", ["empty", "node"])
@pytest.mark.parametrize("manual", [False, True])
def test_queued_upscale_reads_the_image_after_background_removal(texture, tmp_path, monkeypatch, container, manual):
    empty = bpy.data.objects.new("Image", None)
    empty.empty_display_type = "IMAGE"
    empty.data = texture.image
    bpy.context.collection.objects.link(empty)
    owner = empty if container == "empty" else texture
    context = SimpleNamespace(object=empty, scene=bpy.context.scene) if container == "empty" else texture_context(texture)
    context.window_manager = Mock()
    context.window = None
    original = texture.image
    calls = []

    def predict(name, parameters):
        calls.append(name)
        if name == "upscale_image":
            pixels = np.load(parameters["inputs"][0])
            np.testing.assert_allclose(pixels[..., 3], 64 if manual else 96, atol=1)
        yield .5, "Working"
        return SimpleNamespace(file=lambda key: write_result(tmp_path, f"{key}.npy"))

    for module in (remove_bg, upscale):
        monkeypatch.setattr(module, "model_job_parameters", lambda _: {})
    monkeypatch.setattr(runtime, "call", predict)
    monkeypatch.setattr(runtime, "_ensure_timer", Mock())
    first = image_job_state(remove_bg.RemoveBg, report=Mock())
    second = image_job_state(upscale.Upscale, report=Mock())
    try:
        assert first.execute(context) == {"RUNNING_MODAL"}
        assert second.execute(context) == {"RUNNING_MODAL"}
        assert calls == ["remove_bg"] and second._job.state == "queued"
        first._job.wait()
        assert calls == ["remove_bg"]
        assert owner_image(owner) != original
        if manual:
            replacement = bpy.data.images.new("Manual", 4, 3, alpha=True)
            replacement.pixels.foreach_set(np.tile([.2, .3, .4, .25], 12).astype(np.float32))
            assign_owner_image(owner, replacement)
        context.object = None
        texture.id_data.nodes.active = None
        second._job.wait()
        assert calls == ["remove_bg", "upscale_image"]
        assert tuple(owner_image(owner).size) == (8, 6)
        assert tuple(original.size) == (4, 3)
    finally:
        runtime.disable()


@pytest.mark.parametrize("missing", ["node", "empty", "image"])
def test_queued_upscale_requires_a_live_container_with_an_image(texture, monkeypatch, missing):
    job = image_job_state(upscale.Upscale)
    monkeypatch.setattr(upscale, "model_job_parameters", lambda _: {})
    if missing == "node":
        job.bind(texture_context(texture))
        texture.id_data.nodes.remove(texture)
    else:
        empty = bpy.data.objects.new("Image", None)
        empty.empty_display_type = "IMAGE"
        empty.data = texture.image
        job.bind(SimpleNamespace(object=empty, scene=bpy.context.scene))
        if missing == "empty":
            bpy.data.objects.remove(empty)
        else:
            empty.data = None
    with pytest.raises(RuntimeError, match="no longer available"):
        next(job.run())


@pytest.mark.parametrize("same_target,shared,delete_target", [
    (False, False, False), (True, False, False), (True, True, False), (False, False, True),
])
def test_queued_edits_capture_inputs_and_apply_in_order(tmp_path, same_target, shared, delete_target):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("A", width=4, height=3, alpha=True)
    image.filepath_raw = str(tmp_path / "input.png")
    image.file_format = "PNG"
    image.pixels.foreach_set(np.ones(4 * 3 * 4, np.float32))
    image.save()
    image.source = "FILE"
    image.pack()
    a = bpy.data.objects.new("A", None)
    a.empty_display_type = "IMAGE"
    a.data = image
    bpy.context.collection.objects.link(a)
    b = bpy.data.objects.new("B", None)
    b.empty_display_type = "IMAGE"
    b.data = image if shared else image.copy()
    b.data.pack()
    bpy.context.collection.objects.link(b)
    inputs = []

    def predict(name, parameters):
        assert name == "remove_bg"
        assert all(not path.exists() for path in inputs)
        inputs.append(Path(parameters["inputs"][0]))
        assert inputs[-1].is_file()
        return {"job_id": str(len(inputs)), "directory": str(tmp_path)}

    def submit(obj):
        operator = image_job_state(remove_bg.RemoveBg, report=Mock())
        context = SimpleNamespace(object=obj, scene=bpy.context.scene,
                                  space_data=SimpleNamespace(type="VIEW_3D"),
                                  window=None, window_manager=Mock())
        assert operator.execute(context) == {"RUNNING_MODAL"}
        context.object = None
        return operator._job

    write_result(tmp_path, "alpha.npy")
    status = {"state": "succeeded", "result": {"alpha": "alpha.npy"}}
    with (
        patch.object(remove_bg, "model_job_parameters", side_effect=lambda _: {}),
        patch.object(runtime, "can_submit", return_value=True),
        patch.object(runtime, "_redraw_ui"), patch.object(runtime, "_ensure_timer"),
        patch.object(runtime.server, "submit", side_effect=predict), patch.object(runtime.server, "poll"),
        patch.object(runtime.server, "mark_job_complete"),
        patch.object(runtime.server, "status", return_value=status),
    ):
        first = submit(a)
        second = submit(a if same_target else b)
        assert len(inputs) == 1 and second.state == "queued"
        if delete_target:
            bpy.data.objects.remove(a, do_unlink=True)
        second.wait()
        assert first.state == ("failed" if delete_target else "succeeded")
        assert len(inputs) == 2 and not runtime.jobs
        assert all(not path.exists() for path in inputs)
        if not delete_target:
            np.testing.assert_allclose(image_rgba(a.data)[..., 3], .25 if same_target else .5, atol=1/255)
        np.testing.assert_allclose(image_rgba(b.data)[..., 3], 1 if same_target else .5, atol=1/255)


@pytest.mark.parametrize("kind", ["dirty", "generated"])
def test_input_snapshot_exports_current_unsaved_pixels(tmp_path, kind):
    from anyimage.common.image import image_pixels

    if kind == "dirty":
        original = tmp_path / "original.png"
        Image.new("RGBA", (2, 1), (255, 0, 0, 255)).save(original)
        image = bpy.data.images.load(str(original), check_existing=False)
    else:
        image = bpy.data.images.new("Generated input", width=2, height=1, alpha=True)
    image.colorspace_settings.name = "sRGB"
    image.alpha_mode = "STRAIGHT"
    image.pixels.foreach_set([0.1, 0.4, 0.7, 0.5, 0.8, 0.2, 0.3, 1.0])
    image.update()
    before = image_pixels(image)
    settings = image.source, image.filepath_raw, image.file_format
    try:
        path = prepare_ai_input(image, image_rgba(image), path=tmp_path / "input.npy")
        np.testing.assert_allclose(np.load(path).reshape(-1) / 255, before, atol=1 / 255)
        np.testing.assert_array_equal(image_pixels(image), before)
        assert (image.source, image.filepath_raw, image.file_format) == settings
        if kind == "dirty":
            with Image.open(original) as disk:
                assert disk.getpixel((0, 0)) == (255, 0, 0, 255)
    finally:
        bpy.data.images.remove(image)
