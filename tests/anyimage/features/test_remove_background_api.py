"""Exercise explicit background edits without depending on viewport selection."""

from types import SimpleNamespace
from unittest.mock import Mock

import bpy
import numpy as np
import pytest

import anyimage
from anyimage.common.image import TEMPORARY_IMAGE_PREVIEW_PROPERTY, image_rgba
from anyimage.common.image_target import object_image_texture
from anyimage.features import remove_background
from tests.support.image_texture import texture, write_result


@pytest.fixture
def prediction(tmp_path, monkeypatch):
    def predict(name, parameters):
        assert name == "remove_background"
        yield .5, "Processing"
        return SimpleNamespace(file=lambda key: write_result(tmp_path, f"{key}.npy"))

    monkeypatch.setattr(remove_background, "model_job_parameters", lambda model: {})
    monkeypatch.setattr(anyimage.runtime, "_ensure_timer", Mock())
    call = Mock(side_effect=predict)
    monkeypatch.setattr(anyimage.runtime, "call", call)
    yield call
    assert not anyimage.runtime.jobs


@pytest.mark.parametrize("kind", ["object", "node", "world", "empty"])
def test_remove_background_edits_only_the_submitted_target(texture, prediction, kind):
    source = texture.image
    previous = image_rgba(source).copy()
    obj = bpy.data.objects.new("Object", bpy.data.meshes.new("Mesh"))
    obj.data.materials.append(bpy.data.materials["Texture material"])
    other = obj.copy()
    bpy.context.collection.objects.link(obj)
    bpy.context.collection.objects.link(other)
    bpy.context.view_layer.objects.active = other
    texture.id_data.nodes.active = texture.id_data.nodes["Principled BSDF"]
    if kind == "object":
        target = obj
    elif kind == "node":
        target = texture
    elif kind == "world":
        world = bpy.data.worlds.new("World")
        world.use_nodes = True
        target = world.node_tree.nodes.new("ShaderNodeTexEnvironment")
        target.image = source
    else:
        target = bpy.data.objects.new("Image", None)
        target.empty_display_type = "IMAGE"
        target.data = source
        bpy.context.collection.objects.link(target)

    done = []
    job = anyimage.remove_background(target, on_done=done.append)
    assert not job.done and job.result is None
    assert job.wait() == target and done == [job]
    prediction.assert_called_once()
    assert bpy.context.object == other
    if kind == "object":
        assert obj.active_material != other.active_material
        result = object_image_texture(obj).image
    elif kind == "empty":
        assert target.use_empty_image_alpha
        result = target.data
    else:
        result = target.image
    if kind == "node":
        assert obj.active_material == other.active_material
        assert object_image_texture(other).image == result
    else:
        np.testing.assert_array_equal(image_rgba(object_image_texture(other).image), previous)
    np.testing.assert_allclose(image_rgba(result)[..., 3], previous[..., 3] * .5, atol=1 / 255)


def test_remove_background_never_falls_back_to_active_object(texture, prediction):
    active = bpy.data.objects.new("Active", None)
    active.empty_display_type = "IMAGE"
    active.data = texture.image
    bpy.context.collection.objects.link(active)
    bpy.context.view_layer.objects.active = active
    for target in (None, texture.image, texture.id_data.nodes["Principled BSDF"]):
        job = anyimage.remove_background(target)
        assert job.done and job.state == "failed" and job.result is None
    texture.image[TEMPORARY_IMAGE_PREVIEW_PROPERTY] = True
    assert anyimage.remove_background(texture).state == "failed"
    prediction.assert_not_called()


def test_remove_background_rejects_rebound_node(texture, prediction):
    job = anyimage.remove_background(texture)
    texture.image = bpy.data.images.new("Replacement", width=4, height=3)
    with pytest.raises(RuntimeError, match="no longer available"):
        job.wait()
    assert job.result is None and texture.image.name == "Replacement"


def test_callbacks_chain_background_cutout_and_bake(texture, prediction):
    source = bpy.data.objects.new("Source", None)
    source.empty_display_type = "IMAGE"
    source.data = texture.image
    bpy.context.collection.objects.link(source)
    baked = []

    def bake(job):
        baked.append(anyimage.bake_mesh(job.result))

    def cut(job):
        anyimage.cutout(job.result, shape="SOLID", alpha_threshold=.2, edge_length=.25, on_done=bake)

    bpy.utils.register_class(anyimage.Settings)
    bpy.types.Scene.anyimage_settings = bpy.props.PointerProperty(type=anyimage.Settings)
    try:
        first = anyimage.remove_background(source, on_done=cut)
        assert first.wait() == source
        mesh, = baked
        assert mesh.type == "MESH" and not mesh.modifiers
        assert mesh.data.uv_layers.active and len(mesh.data.polygons)
    finally:
        del bpy.types.Scene.anyimage_settings
        bpy.utils.unregister_class(anyimage.Settings)
