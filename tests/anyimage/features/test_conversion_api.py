"""Test public conversions on non-active Image Empties."""

from types import SimpleNamespace

import bpy
import numpy as np
import pytest
from PIL import Image

import anyimage
from anyimage.features import to_depth_plane, to_panorama
from server.media import write_float_exr


@pytest.fixture
def source():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    obj = bpy.data.objects.new("Target", None)
    obj.empty_display_type = "IMAGE"
    obj.data = bpy.data.images.new("Target", width=16, height=8)
    obj.data.pixels.foreach_set(np.ones(16 * 8 * 4, np.float32))
    other = obj.copy()
    for item in (obj, other):
        bpy.context.collection.objects.link(item)
    bpy.context.view_layer.objects.active = other
    other.select_set(True)
    yield obj
    anyimage.runtime.disable()
    bpy.ops.wm.read_factory_settings(use_empty=True)


@pytest.mark.parametrize("convert,group", [
    (anyimage.convert_to_plane, "O Plane"),
    (anyimage.convert_to_depth_plane, "O Depth Plane"),
    (anyimage.convert_to_relief_plane, "O Depth Relief"),
    (anyimage.convert_to_panorama, "O Depth Panorama"),
])
def test_conversion_returns_result_without_changing_other_selection(source, tmp_path, monkeypatch, convert, group):
    def predict(name, parameters):
        if group == "O Depth Panorama":
            assert name == "generate_panorama_geometry"
        else:
            assert name == "generate_depth_plane_geometry"
            assert parameters["plane_type"] == {"O Depth Plane": "DEPTH", "O Depth Relief": "RELIEF"}[group]
        yield .5, "Processing"
        write_float_exr(np.ones((8, 16, 4), np.float32), tmp_path / "depth.exr")
        Image.new("RGB", (16, 8), (128, 128, 255)).save(tmp_path / "normal.png")
        return SimpleNamespace(
            file=lambda key: tmp_path / ("depth.exr" if key == "depth" else "normal.png"),
            value={"intrinsics": [[16, 0, 8], [0, 16, 4], [0, 0, 1]]},
        )

    monkeypatch.setattr(to_depth_plane, "geometry_job_parameters", lambda _: {})
    monkeypatch.setattr(to_panorama, "geometry_job_parameters", lambda _: {})
    monkeypatch.setattr(anyimage.runtime, "call", predict)
    collections = {bpy.data.collections.new(name) for name in ("Foreground", "Props")}
    for collection in collections:
        bpy.context.scene.collection.children.link(collection)
        bpy.context.view_layer.layer_collection.children[collection.name].exclude = True
        collection.objects.link(source)
    bpy.context.collection.objects.unlink(source)
    other = bpy.context.object
    image, name = source.data, source.name
    done = []
    job = convert(source, on_done=done.append)
    result = job.wait()
    assert result == job.result and done == [job] and not anyimage.runtime.jobs
    assert bpy.context.object == other and other.select_get() and other.data == image
    assert result == bpy.data.objects[name]
    assert set(result.users_collection) == collections
    assert result.modifiers[0].node_group.name == group
    if group == "O Depth Panorama":
        world = bpy.context.scene.world
        environment = next(n for n in world.node_tree.nodes if n.type == "TEX_ENVIRONMENT")
        assert environment.image in [n.image for n in result.active_material.node_tree.nodes if n.type == "TEX_IMAGE"]


def test_convert_to_world_returns_world_without_changing_other_selection(source):
    other = bpy.context.object
    image, name = source.data, source.name
    world = anyimage.convert_to_world(source)
    assert world == bpy.context.scene.world and name not in bpy.data.objects
    assert bpy.context.object == other and other.select_get() and other.data == image


def test_conversion_rejects_source_shared_between_scenes(source):
    other = bpy.data.scenes.new("Other")
    other.collection.objects.link(source)
    with pytest.raises(ValueError, match="Make a copy"):
        anyimage.convert_to_world(source)
    for convert in (anyimage.convert_to_plane, anyimage.convert_to_depth_plane,
                    anyimage.convert_to_relief_plane, anyimage.convert_to_panorama):
        with pytest.raises(RuntimeError, match="Make a copy"):
            convert(source).wait()
    assert set(source.users_scene) == {bpy.context.scene, other}
    assert not bpy.context.scene.world and not bpy.data.meshes


def test_invalid_conversion_never_uses_active_image(source):
    active = bpy.context.object
    bpy.context.collection.objects.unlink(source)
    for target in (None, active.data, source):
        with pytest.raises(ValueError, match="Image Empty"):
            anyimage.convert_to_world(target)
        for convert in (anyimage.convert_to_plane, anyimage.convert_to_depth_plane,
                        anyimage.convert_to_relief_plane, anyimage.convert_to_panorama):
            job = convert(target)
            assert job.state == "failed" and "Image Empty" in job.error
    assert bpy.context.object == active and active.type == "EMPTY" and not bpy.context.scene.world


def test_plane_job_uses_pending_source_transform(source):
    other = bpy.context.object
    anyimage.convert_to_plane(source).wait()
    other.location = (4, 5, 6)
    plane = anyimage.convert_to_plane(other).wait()
    assert tuple(plane.location) == (4, 5, 6)


def test_plane_keeps_excluded_collection_without_selecting_result(source):
    collection = bpy.data.collections.new("Excluded")
    bpy.context.scene.collection.children.link(collection)
    collection.objects.link(source)
    bpy.context.collection.objects.unlink(source)
    bpy.context.view_layer.layer_collection.children[collection.name].exclude = True
    bpy.context.view_layer.objects.active = None
    plane = anyimage.convert_to_plane(source).wait()
    assert plane.users_collection == (collection,)
    assert bpy.context.object is None


@pytest.mark.parametrize("convert", [lambda obj: anyimage.convert_to_plane(obj).wait(), anyimage.convert_to_world])
def test_undo_conversion_restores_unsaved_image(source, convert):
    bpy.context.object.data = source.data.copy()
    name = source.name
    original = source.data.pixels[:]
    bpy.ops.ed.undo_push(message="Before conversion")
    convert(source)
    assert bpy.ops.ed.undo() == {"FINISHED"}
    restored = bpy.data.objects[name]
    assert restored.type == "EMPTY" and restored.data.pixels[:] == original
