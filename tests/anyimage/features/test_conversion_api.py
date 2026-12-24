"""Test public conversions on non-active Image Empties."""

from types import SimpleNamespace
from unittest.mock import patch

import bpy
import numpy as np
import pytest
from PIL import Image

import anyimage
from anyimage.common import ai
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


@pytest.mark.parametrize("queued", [False, True])
@pytest.mark.parametrize("convert,group", [
    (anyimage.to_plane, "O Plane"),
    (anyimage.to_depth_plane, "O Depth Plane"),
    (anyimage.to_relief_plane, "O Depth Relief"),
    (anyimage.to_panorama, "O Depth Panorama"),
])
def test_conversion_writes_to_submitted_scene(source, tmp_path, monkeypatch, convert, group, queued):
    def hold_queue():
        yield

    def predict(name, parameters):
        if group == "O Depth Panorama":
            assert name == "generate_panorama_geometry"
        else:
            assert name == "generate_depth_plane_geometry"
            assert parameters["normal_space"] == {"O Depth Plane": "OBJECT", "O Depth Relief": "TANGENT"}[group]
        yield .5, "Processing"
        write_float_exr(np.ones((8, 16, 4), np.float32), tmp_path / "depth.exr")
        Image.new("RGB", (16, 8), (128, 128, 255)).save(tmp_path / "normal.png")
        return SimpleNamespace(
            file=lambda key: tmp_path / ("depth.exr" if key == "depth" else "normal.png"),
            value={"intrinsics": [[16, 0, 8], [0, 16, 4], [0, 0, 1]]},
        )

    monkeypatch.setattr(ai, "geometry_job_parameters", lambda _: {})
    monkeypatch.setattr(anyimage.runtime, "call", predict)
    collections = {bpy.data.collections.new(name) for name in ("Foreground", "Props")}
    for collection in collections:
        bpy.context.scene.collection.children.link(collection)
        bpy.context.view_layer.layer_collection.children[collection.name].exclude = True
        collection.objects.link(source)
    bpy.context.collection.objects.unlink(source)
    scene = bpy.context.scene
    other = bpy.context.object
    source.data.name = "Poster.png.001"
    image, name = source.data, source.name
    done = []
    if queued:
        anyimage.runtime.submit(hold_queue())
    job = convert(source, on_done=done.append)
    if queued:
        assert job.state == "queued"
    elif convert != anyimage.to_plane:
        assert not job.done
    second = bpy.data.scenes.new("Second")
    bpy.context.window.scene = second
    selected = bpy.data.objects.new("Selected", None)
    second.collection.objects.link(selected)
    bpy.context.view_layer.objects.active = selected
    selected.select_set(True)
    result = job.wait()
    assert result == job.result and done == [job] and not anyimage.runtime.jobs
    assert bpy.context.scene == second and second.world is None
    assert bpy.context.object == selected and selected.select_get()
    assert list(second.objects) == [selected]
    layer = scene.view_layers[0]
    assert layer.objects.active == other and other.select_get(view_layer=layer) and other.data == image
    assert result == bpy.data.objects[name]
    assert set(result.users_collection) == collections
    assert result.modifiers[0].node_group.name == group
    if group != "O Plane":
        assert "Poster.001_depth.exr" in bpy.data.images
        assert "Poster.001_normal.png" in bpy.data.images
    if group == "O Depth Panorama":
        world = scene.world
        environment = next(n for n in world.node_tree.nodes if n.type == "TEX_ENVIRONMENT")
        assert environment.image in [n.image for n in result.active_material.node_tree.nodes if n.type == "TEX_IMAGE"]


def test_to_world_returns_world_without_changing_other_selection(source):
    other = bpy.context.object
    image, name = source.data, source.name
    image.scale(31, 20)
    area = next(area for area in bpy.context.screen.areas if area.type == "VIEW_3D")
    with bpy.context.temp_override(area=area), patch("anyimage.features.to_world.panorama_crop_warning") as warning:
        world = anyimage.to_world(source)
        shading = bpy.context.space_data.shading
        assert shading.type == "SOLID" and not shading.use_scene_world
    warning.assert_not_called()
    environment = next(n for n in world.node_tree.nodes if n.type == "TEX_ENVIRONMENT")
    assert tuple(environment.image.size) == (30, 15)
    assert world == bpy.context.scene.world and name not in bpy.data.objects
    assert bpy.context.object == other and other.select_get() and other.data == image


def test_conversion_rejects_source_shared_between_scenes(source):
    other = bpy.data.scenes.new("Other")
    other.collection.objects.link(source)
    with pytest.raises(ValueError, match="Make a copy"):
        anyimage.to_world(source)
    for convert in (anyimage.to_plane, anyimage.to_depth_plane,
                    anyimage.to_relief_plane, anyimage.to_panorama):
        with pytest.raises(RuntimeError, match="Make a copy"):
            convert(source).wait()
    assert set(source.users_scene) == {bpy.context.scene, other}
    assert not bpy.context.scene.world and not bpy.data.meshes


def test_invalid_conversion_never_uses_active_image(source):
    active = bpy.context.object
    bpy.context.collection.objects.unlink(source)
    for target in (None, active.data, source):
        with pytest.raises(ValueError, match="Image Empty"):
            anyimage.to_world(target)
        for convert in (anyimage.to_plane, anyimage.to_depth_plane,
                        anyimage.to_relief_plane, anyimage.to_panorama):
            job = convert(target)
            assert job.state == "failed" and "Image Empty" in job.error
    assert bpy.context.object == active and active.type == "EMPTY" and not bpy.context.scene.world


@pytest.mark.parametrize("removed", ["scene", "view_layer"])
def test_depth_job_fails_safely_when_destination_is_removed(source, monkeypatch, removed):
    def predict(name, parameters):
        yield

    monkeypatch.setattr(ai, "geometry_job_parameters", lambda _: {})
    monkeypatch.setattr(anyimage.runtime, "call", predict)
    scene = bpy.context.scene
    done = []
    job = anyimage.to_depth_plane(source, on_done=done.append)
    invalid = anyimage.to_depth_plane(None, on_done=done.append)
    assert invalid.state == "queued"
    other = bpy.data.scenes.new("Other")
    bpy.context.window.scene = other
    if removed == "scene":
        bpy.data.scenes.remove(scene)
    else:
        scene.view_layers.new("Other layer")
        scene.view_layers.remove(scene.view_layers[0])
    with pytest.raises(RuntimeError, match="original scene or view layer"):
        job.wait()
    with pytest.raises(RuntimeError, match="Image Empty"):
        invalid.wait()
    assert done == [job, invalid] and not other.objects


def test_plane_job_uses_pending_source_transform(source):
    other = bpy.context.object
    area = next(area for area in bpy.context.screen.areas if area.type == "VIEW_3D")
    with bpy.context.temp_override(area=area):
        anyimage.to_plane(source).wait()
        assert bpy.context.space_data.shading.type == "SOLID"
    other.location = (4, 5, 6)
    plane = anyimage.to_plane(other).wait()
    assert tuple(plane.location) == (4, 5, 6)


def test_plane_keeps_excluded_collection_without_selecting_result(source):
    collection = bpy.data.collections.new("Excluded")
    bpy.context.scene.collection.children.link(collection)
    collection.objects.link(source)
    bpy.context.collection.objects.unlink(source)
    bpy.context.view_layer.layer_collection.children[collection.name].exclude = True
    bpy.context.view_layer.objects.active = None
    plane = anyimage.to_plane(source).wait()
    assert plane.users_collection == (collection,)
    assert bpy.context.object is None


@pytest.mark.parametrize("convert", [lambda obj: anyimage.to_plane(obj).wait(), anyimage.to_world])
def test_undo_conversion_restores_unsaved_image(source, convert):
    bpy.context.object.data = source.data.copy()
    name = source.name
    original = source.data.pixels[:]
    bpy.ops.ed.undo_push(message="Before conversion")
    convert(source)
    assert bpy.ops.ed.undo() == {"FINISHED"}
    restored = bpy.data.objects[name]
    assert restored.type == "EMPTY" and restored.data.pixels[:] == original
