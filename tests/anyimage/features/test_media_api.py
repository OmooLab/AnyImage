"""Exercise explicit media operations without relying on editor selection."""

from types import SimpleNamespace

import bpy
import numpy as np
import pytest

import anyimage
from anyimage.common.image import image_rgba
from anyimage.common.image_target import object_image_texture
from anyimage.features import remove_bg, upscale
from tests.support.color_reference import create_image_empty, create_rgba_image, registered_color_reference
from tests.support.image_texture import texture, write_result


@pytest.fixture(autouse=True)
def stop_media_jobs():
    yield
    anyimage.runtime.disable()


def test_upscale_explicit_texture(texture, monkeypatch, tmp_path):
    def predict(name, parameters):
        assert name == "upscale_image"
        yield .5, "Processing"
        return SimpleNamespace(file=lambda key: write_result(tmp_path, f"{key}.npy"))

    monkeypatch.setattr(upscale, "model_job_parameters", lambda _: {})
    monkeypatch.setattr(anyimage.runtime, "call", predict)
    other = create_image_empty("Other", texture.image)
    bpy.context.view_layer.objects.active = other
    texture.id_data.nodes.active = texture.id_data.nodes["Principled BSDF"]
    done = []
    job = anyimage.upscale(texture, on_done=done.append)
    assert not job.done and job.wait() == texture and done == [job]
    assert tuple(texture.image.size) == (8, 6)
    assert tuple(other.data.size) == (4, 3) and bpy.context.object == other


def test_queued_api_edits_keep_material_slot_and_settings(texture, monkeypatch, tmp_path):
    obj = bpy.data.objects.new("Target", bpy.data.meshes.new("Mesh"))
    bpy.context.collection.objects.link(obj)
    material = bpy.data.materials["Texture material"]
    obj.data.materials.append(material)
    obj.data.materials.append(material.copy())
    other = obj.material_slots[1].material.node_tree.nodes[texture.name]
    obj.active_material_index = 0

    def predict(name, parameters):
        if name == "upscale_image":
            pixels = np.load(parameters["inputs"][0])
            np.testing.assert_allclose(pixels[..., 3], 96, atol=1)
        yield .5, "Processing"
        return SimpleNamespace(file=lambda key: write_result(tmp_path, f"{key}.npy"))

    for module in (remove_bg, upscale):
        monkeypatch.setattr(module, "model_job_parameters", lambda _: {})
    monkeypatch.setattr(anyimage.runtime, "call", predict)
    first = anyimage.remove_bg(obj)
    second = anyimage.upscale(obj)
    assert second.state == "queued"
    obj.active_material_index = 1
    monkeypatch.setattr(upscale, "configured_max_ai_input_size", lambda _: 1)
    bpy.context.window.scene = bpy.data.scenes.new("Other")
    assert second.wait() == first.result == obj
    assert tuple(texture.image.size) == (8, 6)
    assert tuple(other.image.size) == (4, 3)
    assert obj.active_material_index == 1


def test_queued_match_uses_submitted_reference_and_latest_image(texture, registered_color_reference):
    def hold():
        yield

    settings = bpy.context.scene.anyimage_settings
    settings.color_reference = create_rgba_image("Warm", np.full((4, 4, 4), (.8, .3, .1, 1)))
    anyimage.runtime.submit(hold())
    job = anyimage.match_color_ref(texture, color=1, lightness=1)
    assert job.state == "queued"
    settings.color_reference = None
    bpy.context.window.scene = bpy.data.scenes.new("Other")
    texture.image = create_rgba_image("Replacement", np.full((4, 4, 4), (.1, .3, .8, .5)))
    assert job.wait() == texture
    assert tuple(texture.image.size) == (4, 4)
    red, green, blue, alpha = image_rgba(texture.image)[0, 0]
    assert red > green > blue and alpha == pytest.approx(.5, abs=1 / 255)


def test_match_color_ref_explicit_object_matches_operator(texture, registered_color_reference):
    reference = create_image_empty("Reference", create_rgba_image("Warm", np.full((4, 4, 4), (.8, .3, .1, 1))))
    obj = bpy.data.objects.new("Target", bpy.data.meshes.new("Mesh"))
    obj.data.materials.append(bpy.data.materials["Texture material"])
    other = obj.copy()
    bpy.context.collection.objects.link(obj)
    bpy.context.collection.objects.link(other)
    bpy.context.view_layer.objects.active = other
    before = image_rgba(texture.image)
    assert anyimage.set_color_ref(texture) == texture
    assert "anyimage_identity" not in texture
    assert anyimage.set_color_ref(reference) == reference
    assert bpy.context.scene.anyimage_settings.color_reference == reference.data
    assert anyimage.match_color_ref(obj).wait() == obj
    actual = image_rgba(object_image_texture(obj).image)
    assert not np.array_equal(actual[..., :3], before[..., :3])
    np.testing.assert_array_equal(actual[..., 3], before[..., 3])
    np.testing.assert_array_equal(image_rgba(object_image_texture(other).image), before)
    assert bpy.context.object == other
    assert bpy.ops.anyimage.match_color_ref() == {"FINISHED"}
    np.testing.assert_array_equal(image_rgba(object_image_texture(other).image), actual)


def test_match_color_ref_rejects_invalid_settings_without_edits(texture, registered_color_reference):
    before = image_rgba(texture.image)
    assert anyimage.match_color_ref(texture).state == "failed"
    assert anyimage.set_color_ref(texture) == texture
    assert anyimage.match_color_ref(texture).state == "failed"
    for options in ({"color": -1}, {"lightness": 1.01}, {"color": float("nan")}):
        job = anyimage.match_color_ref(texture, **options)
        assert job.state == "failed" and "between 0 and 1" in job.error
    np.testing.assert_array_equal(image_rgba(texture.image), before)
