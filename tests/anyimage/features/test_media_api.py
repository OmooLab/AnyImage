"""Exercise explicit media operations without relying on editor selection."""

from types import SimpleNamespace

import bpy
import numpy as np
import pytest

import anyimage
from anyimage.common.image import image_rgba
from anyimage.common.image_target import object_image_texture
from anyimage.features import upscale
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


def test_match_color_reference_explicit_object_matches_operator(texture, registered_color_reference):
    reference = create_image_empty("Reference", create_rgba_image("Warm", np.full((4, 4, 4), (.8, .3, .1, 1))))
    obj = bpy.data.objects.new("Target", bpy.data.meshes.new("Mesh"))
    obj.data.materials.append(bpy.data.materials["Texture material"])
    other = obj.copy()
    bpy.context.collection.objects.link(obj)
    bpy.context.collection.objects.link(other)
    bpy.context.view_layer.objects.active = other
    before = image_rgba(texture.image)
    assert anyimage.set_color_reference(texture) == texture
    assert "anyimage_identity" not in texture
    assert anyimage.set_color_reference(reference) == reference
    assert bpy.context.scene.anyimage_settings.color_reference == reference.data
    assert anyimage.match_color_reference(obj).wait() == obj
    actual = image_rgba(object_image_texture(obj).image)
    assert not np.array_equal(actual[..., :3], before[..., :3])
    np.testing.assert_array_equal(actual[..., 3], before[..., 3])
    np.testing.assert_array_equal(image_rgba(object_image_texture(other).image), before)
    assert bpy.context.object == other
    assert bpy.ops.anyimage.match_color_reference() == {"FINISHED"}
    np.testing.assert_array_equal(image_rgba(object_image_texture(other).image), actual)


def test_match_color_reference_rejects_invalid_settings_without_edits(texture, registered_color_reference):
    before = image_rgba(texture.image)
    assert anyimage.match_color_reference(texture).state == "failed"
    assert anyimage.set_color_reference(texture) == texture
    assert anyimage.match_color_reference(texture).state == "failed"
    for options in ({"color": -1}, {"lightness": 1.01}, {"color": float("nan")}):
        job = anyimage.match_color_reference(texture, **options)
        assert job.state == "failed" and "between 0 and 1" in job.error
    np.testing.assert_array_equal(image_rgba(texture.image), before)
