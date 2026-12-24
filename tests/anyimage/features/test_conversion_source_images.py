"""Verify conversion ownership, source recovery, and persistent color data."""

from types import SimpleNamespace

import bpy
import numpy as np
import pytest
from PIL import Image

from anyimage.common import ai, conversion as planes, image as images, material
from anyimage.common.color_space import srgb_to_linear_rgb
from anyimage.features import to_plane as operators
from anyimage.features import to_depth_plane as conversion
from tests.support.image_texture import image_job_state, resume_job


@pytest.fixture
def source():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Source.png", width=2, height=1, alpha=True)
    image.pixels.foreach_set([0.2, 0.4, 0.8, 0.25, 0.6, 0.3, 0.1, 0])
    obj = bpy.data.objects.new("Source", None)
    obj.empty_display_type = "IMAGE"
    obj.data = image
    bpy.context.collection.objects.link(obj)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    yield obj
    bpy.ops.wm.read_factory_settings(use_empty=True)


def share_image(source, sharing):
    if sharing == "visible":
        bpy.context.collection.objects.link(source.copy())
    elif sharing == "material":
        existing = bpy.data.materials.new("Existing")
        existing.use_nodes = True
        existing.node_tree.nodes.new("ShaderNodeTexImage").image = source.data


def finish_depth_conversion(steps, monkeypatch):
    def load_depth(*_, **kwargs):
        image = bpy.data.images.new("Depth", width=2, height=1, float_buffer=True)
        image.colorspace_settings.name = "Non-Color"
        image.pixels.foreach_set(np.ones(8, dtype=np.float32))
        return image

    monkeypatch.setattr(conversion, "load_geometry_image", load_depth)
    result = SimpleNamespace(file=lambda key: key, value={"intrinsics": [[2, 0, 1], [0, 2, 0.5], [0, 0, 1]]})
    list(resume_job(steps, result))


def run_conversion(source, entry, monkeypatch):
    if entry == "PLANE":
        operator = image_job_state(operators.ToPlane)
        operator.bind(bpy.context)
        assert not list(operator.run())
    else:
        monkeypatch.setattr(conversion, "push_edit_undo", lambda label: None)
        operator = image_job_state(conversion.ToDepthPlane if entry == "DEPTH" else conversion.ToReliefPlane)
        monkeypatch.setattr(ai, "geometry_job_parameters", lambda _: {})
        operator.bind(bpy.context)
        steps = operator.run()
        assert next(steps).name == "generate_depth_plane_geometry"
        finish_depth_conversion(steps, monkeypatch)
    return bpy.context.object


@pytest.mark.parametrize("entry", ["PLANE", "DEPTH", "RELIEF"])
def test_conversion_requests_material_preview(source, monkeypatch, entry):
    calls = []
    module = operators if entry == "PLANE" else conversion
    monkeypatch.setattr(module, "configure_viewport_shading", lambda layer, area: calls.append((layer, area)))
    run_conversion(source, entry, monkeypatch)
    assert calls == [(bpy.context.view_layer, bpy.context.area)]


@pytest.mark.parametrize("entry,sharing", [
    ("PLANE", "none"),
    ("PLANE", "material"),
    ("DEPTH", "visible"),
])
def test_conversion_selects_source_by_empty_identity(source, monkeypatch, entry, sharing):
    share_image(source, sharing)
    original = source.data
    before = images.image_pixels(original)
    name, path = original.name, original.filepath_raw
    obj = run_conversion(source, entry, monkeypatch)
    color = next(n.image for n in obj.data.materials[0].node_tree.nodes if n.type == "TEX_IMAGE")
    assert color != original
    assert color.name == "Source_color.exr"
    assert color.filepath_raw != original.filepath_raw
    assert original.name == name and original.filepath_raw == path
    assert color.colorspace_settings.name == "Linear Rec.709" and color.alpha_mode == "STRAIGHT"
    assert original.alpha_mode == "STRAIGHT"
    np.testing.assert_array_equal(images.image_pixels(original), before)
    np.testing.assert_allclose(images.image_pixels(color)[3::4], before[3::4], atol=.0005)
    if sharing == "material":
        existing = bpy.data.materials["Existing"]
        assert next(n.image for n in existing.node_tree.nodes if n.type == "TEX_IMAGE") == original


def test_depth_plane_uses_submitted_color_and_aspect_after_resize(source, monkeypatch):
    bpy.context.scene.view_settings.view_transform = "Standard"
    expected = images.image_rgba(source.data)
    expected[..., :3] = srgb_to_linear_rgb(expected[..., :3]) * expected[..., 3:4]
    validate = conversion.validate_conversion

    def resize_then_check(scene, view_layer, owner):
        source.data.scale(1, 4)
        source.data.pixels.foreach_set(np.zeros(16, dtype=np.float32))
        validate(scene, view_layer, owner)

    monkeypatch.setattr(conversion, "validate_conversion", resize_then_check)
    obj = run_conversion(source, "DEPTH", monkeypatch)
    color = next(node.image for node in obj.active_material.node_tree.nodes if node.type == "TEX_IMAGE")
    assert tuple(color.size) == (2, 1)
    assert color.colorspace_settings.name == "Linear Rec.709"
    np.testing.assert_allclose(images.image_rgba(color), expected, atol=.0005)
    vertices = np.array([vertex.co for vertex in obj.data.vertices])
    assert np.ptp(vertices[:, 0]) == pytest.approx(2 * np.ptp(vertices[:, 2]))


@pytest.mark.parametrize("shared,failure,entry", [
    (False, "material", "PLANE"),
    (True, "modifier", "DEPTH"),
    (False, "finalize", "PLANE"),
])
def test_conversion_failure_restores_image_and_releases_resources(source, monkeypatch, shared, failure, entry):
    if shared:
        share_image(source, "visible")
    source.data.pack()
    source.data.pixels[0] = 0.75
    original = source.data
    state = images.image_content_state(original)
    before = {name: set(getattr(bpy.data, name)) for name in ("images", "objects", "meshes", "materials")}
    def fail(*args, **kwargs):
        raise RuntimeError("Conversion failed")
    if failure == "material":
        monkeypatch.setattr(material, "load_node_group", fail)
    elif failure == "finalize":
        monkeypatch.setattr(planes, "finalize_object_result", fail)
    else:
        monkeypatch.setattr(planes, "set_modifier_input", fail)
    with pytest.raises(RuntimeError, match="Conversion failed"):
        run_conversion(source, entry, monkeypatch)
    for name, values in before.items():
        assert set(getattr(bpy.data, name)) == values
    assert source.data == original
    assert (original.colorspace_settings.name, original.alpha_mode) == (state["colorspace"], state["alpha_mode"])
    assert bytes(original.packed_file.data) == state["packed"]
    np.testing.assert_array_equal(original.pixels[:], state["pixels"])


@pytest.mark.parametrize("shared,kind", [(False, "generated"), (True, "file")])
def test_conversion_pixels_survive_library_reload(source, tmp_path, monkeypatch, kind, shared):
    if kind == "file":
        path = tmp_path / "source.png"
        Image.fromarray(np.array([[[51, 102, 204, 64], [153, 76, 25, 0]]], np.uint8)).save(path)
        source.data = bpy.data.images.load(str(path))
    if shared:
        share_image(source, "visible")
    obj = run_conversion(source, "PLANE", monkeypatch)
    color = next(n.image for n in obj.data.materials[0].node_tree.nodes if n.type == "TEX_IMAGE")
    expected = images.image_pixels(color)
    library = tmp_path / "converted.blend"
    bpy.data.libraries.write(str(library), {color})
    with bpy.data.libraries.load(str(library)) as (saved, loaded):
        loaded.images = saved.images
    restored = loaded.images[0]
    assert (restored.colorspace_settings.name, restored.alpha_mode) == (color.colorspace_settings.name, color.alpha_mode)
    np.testing.assert_allclose(images.image_pixels(restored), expected, atol=1 / 255)


@pytest.mark.parametrize("operator_type", [operators.ToPlane, conversion.ToDepthPlane, conversion.ToReliefPlane])
def test_queued_conversion_uses_current_source_image(source, operator_type, monkeypatch):
    monkeypatch.setattr(ai, "geometry_job_parameters", lambda _: {})
    operator = image_job_state(operator_type)
    operator.bind(bpy.context)
    original = source.data
    source.data = bpy.data.images.new("Replacement", 6, 3)
    bpy.data.images.remove(original)
    if operator_type is operators.ToPlane:
        assert not list(operator.run())
        color = next(n.image for n in bpy.context.object.active_material.node_tree.nodes if n.type == "TEX_IMAGE")
        assert tuple(color.size) == (6, 3)
    else:
        steps = operator.run()
        assert next(steps).parameters["output_size"] == (6, 3)
        steps.close()


@pytest.mark.parametrize("entry", ["DEPTH", "RELIEF"])
def test_depth_result_rejects_missing_source_image(source, entry, monkeypatch):
    monkeypatch.setattr(ai, "geometry_job_parameters", lambda _: {})
    operator = image_job_state(conversion.DepthPlaneJob, plane_type=entry)
    operator.bind(bpy.context)
    steps = operator.run()
    assert next(steps).name == "generate_depth_plane_geometry"
    source.data = None
    with pytest.raises(ValueError, match="Image Empty"):
        steps.send(None)


@pytest.mark.parametrize("move", [False, True])
def test_depth_result_rejects_shared_or_moved_source(source, monkeypatch, move):
    monkeypatch.setattr(ai, "geometry_job_parameters", lambda _: {})
    operator = image_job_state(conversion.ToDepthPlane)
    operator.bind(bpy.context)
    steps = operator.run()
    assert next(steps).name == "generate_depth_plane_geometry"
    scene = bpy.data.scenes.new("Other scene")
    scene.collection.objects.link(source)
    if move:
        bpy.context.collection.objects.unlink(source)
    bpy.context.window.scene = scene
    with pytest.raises(ValueError, match="original scene" if move else "Make a copy"):
        steps.send(None)
    assert scene.objects.get(source.name) == source


def test_depth_operator_writes_back_without_changing_other_viewport(source, monkeypatch):
    scene, name = bpy.context.scene, source.name
    scene.view_settings.view_transform = "Standard"
    area = next(area for area in bpy.context.screen.areas if area.type == "VIEW_3D")
    operator = image_job_state(conversion.ToDepthPlane)
    monkeypatch.setattr(ai, "geometry_job_parameters", lambda _: {})
    operator.bind(bpy.context)
    scene.view_settings.view_transform = "AgX"
    bpy.context.window.scene = bpy.data.scenes.new("Other")
    steps = operator.run()
    assert next(steps).name == "generate_depth_plane_geometry"

    with bpy.context.temp_override(area=area):
        finish_depth_conversion(steps, monkeypatch)
        assert bpy.context.space_data.shading.type == "SOLID"
    assert bpy.context.object is None and not bpy.context.scene.objects
    mesh = scene.objects[name]
    assert mesh.type == "MESH"
    color = next(n.image for n in mesh.active_material.node_tree.nodes if n.type == "TEX_IMAGE")
    np.testing.assert_allclose(images.image_rgba(color)[0, 0, :3], srgb_to_linear_rgb(np.array([.2, .4, .8])) * .25,
                               atol=.001)


@pytest.mark.parametrize("shared", [False, True])
def test_plane_undo_redo_restores_image_configuration(source, monkeypatch, shared):
    if shared:
        share_image(source, "visible")
    original_name = source.data.name
    expected = images.image_pixels(source.data)
    bpy.context.preferences.edit.use_global_undo = True
    bpy.utils.register_class(operators.ToPlane)
    try:
        bpy.ops.ed.undo_push(message="Before Plane")
        assert bpy.ops.anyimage.to_plane("EXEC_DEFAULT", True) == {"FINISHED"}
        color_name = "Source_color.exr"
        assert bpy.data.images[color_name].alpha_mode == "STRAIGHT"
        assert bpy.data.images[color_name].colorspace_settings.name == "Linear Rec.709"
        assert bpy.ops.ed.undo() == {"FINISHED"}
        assert bpy.data.objects["Source"].type == "EMPTY"
        assert bpy.data.images[original_name].alpha_mode == "STRAIGHT"
        np.testing.assert_allclose(images.image_pixels(bpy.data.images[original_name]), expected, atol=1 / 255)
        assert bpy.ops.ed.redo() == {"FINISHED"}
        assert bpy.data.objects["Source"].type == "MESH"
        assert bpy.data.images[color_name].alpha_mode == "STRAIGHT"
        assert bpy.data.images[color_name].colorspace_settings.name == "Linear Rec.709"
    finally:
        bpy.utils.unregister_class(operators.ToPlane)


def test_queued_plane_survives_object_and_image_renaming(source):
    operator = image_job_state(operators.ToPlane)
    operator.bind(bpy.context)
    source.name = "Renamed source"
    source.data.name = "Renamed image"
    assert not list(operator.run())
    assert bpy.context.object.name == "Renamed source"
