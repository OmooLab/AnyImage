"""Verify the public panorama entry and transactional Blender result handling."""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

import bpy
import numpy as np
import pytest
from PIL import Image
from mathutils import Matrix

from anyimage.common import ai
from anyimage.features import to_panorama as panorama_feature
from anyimage.features.to_world import ToWorld
from server.media import write_float_exr
from anyimage.common.image import image_rgba
from tests.support.image_texture import finish_steps, image_job_state, resume_job
from anyimage.common.panorama import panorama_crop_bounds


@pytest.mark.parametrize("size, expected", [
    ((32, 16), (0, 0, 32, 16)),
    ((40, 16), (4, 0, 36, 16)),
    ((30, 20), (0, 2, 30, 17)),
    ((31, 20), (0, 2, 30, 17)),
    ((35, 16), (1, 0, 33, 16)),
])
def test_panorama_crop_bounds(size, expected):
    assert panorama_crop_bounds(*size) == expected


@pytest.fixture
def source():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Current panorama", width=32, height=16, alpha=True)
    rgba = np.ones((16, 32, 4), np.float32)
    rgba[:8, :, 3] = 0
    rgba[8:12, :, 3] = 0.5
    image.pixels.foreach_set(rgba.ravel())
    obj = bpy.data.objects.new("Panorama Empty", None)
    obj.empty_display_type = "IMAGE"
    obj.data = image
    bpy.context.collection.objects.link(obj)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    return obj


def test_world_conversion_requires_readable_panorama_dimensions(source):
    assert ToWorld.poll(bpy.context)
    source.data.scale(1, 8)
    assert not ToWorld.poll(bpy.context)
    area = next(area for area in bpy.context.screen.areas if area.type == "VIEW_3D")
    with bpy.context.temp_override(area=area):
        assert ToWorld.execute(SimpleNamespace(report=Mock()), bpy.context) == {"CANCELLED"}
        assert bpy.context.space_data.shading.type == "SOLID"
        assert not bpy.context.space_data.shading.use_scene_world
    source.data.scale(16, 8)
    source.data.source = "SEQUENCE"
    assert not ToWorld.poll(bpy.context)


def test_world_reports_cropped_dimensions_before_conversion(source):
    source.data.scale(31, 20)
    warnings = []

    def report(level, message):
        assert bpy.context.object == source and bpy.context.scene.world is None
        warnings.append((level, message))

    assert ToWorld.execute(SimpleNamespace(report=report), bpy.context) == {"FINISHED"}
    assert warnings == [({"WARNING"}, "Panorama input cropped from 31 x 20 to 30 x 15")]


@pytest.mark.parametrize("use_api", [False, True])
def test_panorama_crops_image_at_job_start_and_only_warns_operator(source, monkeypatch, capfd, use_api):
    from anyimage.runtime import runtime

    def replace_image():
        yield
        source.data = bpy.data.images.new("Replacement", width=31, height=20)

    def submit(name, parameters):
        assert name == "generate_panorama_geometry"
        assert np.load(parameters["input"]).shape == (15, 30, 4)
        return iter(())

    monkeypatch.setattr(ai, "geometry_job_parameters", lambda _: {})
    monkeypatch.setattr(panorama_feature, "create_panorama", lambda *_: None)
    monkeypatch.setattr(panorama_feature, "invoke_ai_setup_if_needed", lambda _operator, _model: None)
    monkeypatch.setattr(runtime, "_ensure_timer", Mock())
    monkeypatch.setattr(runtime, "can_submit", lambda: True)
    monkeypatch.setattr(runtime, "call", submit)
    runtime.submit(replace_image())
    if use_api:
        panorama_feature.to_panorama(source).wait()
    else:
        bpy.utils.register_class(panorama_feature.ToPanorama)
        try:
            assert bpy.ops.anyimage.to_panorama() == {"FINISHED"}
        finally:
            bpy.utils.unregister_class(panorama_feature.ToPanorama)
    warning = "Panorama input cropped from 31 x 20 to 30 x 15"
    assert capfd.readouterr().out.count(warning) == (0 if use_api else 1)


@pytest.mark.parametrize("image_source,size", [("MOVIE", (1, 32)), ("SEQUENCE", (32, 16)), ("FILE", (1, 32))])
def test_direct_execution_rejects_invalid_input(image_source, size, monkeypatch):
    setup = Mock()
    monkeypatch.setattr(ai, "validate_conversion", lambda *_: None)
    monkeypatch.setattr(ai, "geometry_job_parameters", lambda _: {})
    monkeypatch.setattr(panorama_feature, "invoke_ai_setup_if_needed", setup)
    obj = SimpleNamespace(type="EMPTY", empty_display_type="IMAGE", data=SimpleNamespace(source=image_source, size=size))
    shading = SimpleNamespace(type="SOLID", use_scene_world=False)
    area = SimpleNamespace(type="VIEW_3D", spaces=SimpleNamespace(active=SimpleNamespace(shading=shading)))
    context = SimpleNamespace(object=obj, scene=bpy.context.scene, view_layer=bpy.context.view_layer, area=area)
    operator = image_job_state(panorama_feature.ToPanorama, report=Mock())
    operator.bind(context)
    with pytest.raises(ValueError):
        next(operator.run())
    assert shading.type == "SOLID" and not shading.use_scene_world
    setup.assert_not_called()


@pytest.fixture
def artifacts(tmp_path, source, monkeypatch):
    rgba = np.ones((16, 32, 4), np.float32)
    rgba[..., :3] = 3
    write_float_exr(rgba, tmp_path / "depth.exr")
    normal = Image.new("RGBA", (32, 16), (128, 128, 255, 0))
    normal.paste((128, 128, 255, 255), (0, 0, 8, 16))
    normal.save(tmp_path / "object-normal.png")
    files = {"depth": "depth.exr", "object_normal": "object-normal.png"}
    monkeypatch.setattr(ai, "geometry_job_parameters", lambda _: {})
    return SimpleNamespace(directory=tmp_path, file=lambda key: tmp_path / files[key])


def start_panorama():
    operator = image_job_state(panorama_feature.ToPanorama, report=Mock())
    operator.bind(bpy.context)
    steps = operator.run()
    assert next(steps).name == "generate_panorama_geometry"
    return steps


@pytest.mark.parametrize("view_transform", ["AgX", "Standard"])
def test_world_and_panorama_interpret_the_same_srgb_image(source, artifacts, view_transform):
    scene = bpy.context.scene
    scene.view_settings.view_transform = view_transform
    assert source.data.colorspace_settings.name == "sRGB"
    world_source = source.copy()
    bpy.context.collection.objects.link(world_source)
    bpy.context.view_layer.objects.active = world_source
    area = next(area for area in bpy.context.screen.areas if area.type == "VIEW_3D")
    shading = area.spaces.active.shading
    report = Mock()
    with bpy.context.temp_override(area=area):
        assert ToWorld.execute(SimpleNamespace(report=report), bpy.context) == {"FINISHED"}
    report.assert_not_called()
    assert shading.type == "MATERIAL" and shading.use_scene_world
    standalone = next(n.image for n in scene.world.node_tree.nodes if n.type == "TEX_ENVIRONMENT")

    bpy.context.view_layer.objects.active = source
    shading.type = "RENDERED"
    shading.use_scene_world_render = False
    with bpy.context.temp_override(area=area):
        finish_steps(resume_job(start_panorama(), artifacts))
    assert shading.type == "RENDERED" and shading.use_scene_world_render
    panorama = next(n.image for n in scene.world.node_tree.nodes if n.type == "TEX_ENVIRONMENT")
    assert standalone.colorspace_settings.name == panorama.colorspace_settings.name
    assert standalone.alpha_mode == panorama.alpha_mode
    np.testing.assert_allclose(standalone.pixels[:], panorama.pixels[:])


def test_result_replaces_source_with_zero_rotation_and_object_normal_material(source, artifacts, monkeypatch):
    from anyimage.common.node import load_node_group
    saved = load_node_group("O Depth Panorama")
    matrix = Matrix.Translation((2, -3, 4)) @ Matrix.Rotation(0.6, 4, "Y") @ Matrix.Diagonal((2, 3, 4, 1))
    source.matrix_world = matrix
    source.empty_image_offset = (0.3, -0.8)
    undo = Mock()
    monkeypatch.setattr(panorama_feature, "push_edit_undo", undo)
    source_name = source.name
    assert finish_steps(resume_job(start_panorama(), artifacts)) == "Panorama is ready"
    obj = bpy.data.objects[source_name]
    assert obj["o_image_object"] is True
    assert obj.visible_shadow is False
    assert not obj.children
    assert "anyimage_mesh_shape" not in obj
    assert obj.modifiers[0].node_group == saved
    from anyimage.common.node import get_modifier_input, modifier_input_identifier
    assert get_modifier_input(obj.modifiers[0], modifier_input_identifier(saved, "Subdivide")) == 6
    assert get_modifier_input(obj.modifiers[0], modifier_input_identifier(saved, "Horizon Bend")) == pytest.approx(-0.1)
    assert get_modifier_input(obj.modifiers[0], modifier_input_identifier(saved, "Depth Split")) == pytest.approx(0.01)
    assert saved.name == "O Depth Panorama"
    assert obj.name == source_name and obj.type == "MESH"
    np.testing.assert_allclose(obj.location, matrix.translation, atol=1e-6)
    np.testing.assert_allclose(obj.scale, matrix.to_scale(), atol=1e-6)
    np.testing.assert_array_equal(obj.rotation_euler, (0, 0, 0))
    material = obj.data.materials[0]
    assert material.use_backface_culling is True
    assert material.use_backface_culling_shadow is True
    nodes = material.node_tree.nodes
    assert not any(n.bl_idname == "ShaderNodeUVMap" for n in nodes)
    layer = next(n for n in nodes if n.type == "GROUP")
    shader = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    assert layer.node_tree.name == "O Texture to Layer"
    assert layer.inputs["Bump Scale"].default_value == 1.0
    assert layer.inputs["Object Space"].default_value
    assert shader.inputs["Emission Strength"].default_value == 1.0
    assert not shader.inputs["Emission Strength"].is_linked
    assert layer.inputs["Roughness Scale"].default_value == 1
    assert not any(n.type == "ATTRIBUTE" for n in nodes)
    assert not any(n.type in {"TEX_COORD", "VECT_MATH", "MATH"} for n in nodes)
    color = layer.inputs["Color Texture"].links[0].from_node.image
    world = bpy.context.scene.world
    environment = next(n for n in world.node_tree.nodes if n.type == "TEX_ENVIRONMENT")
    background = next(n for n in world.node_tree.nodes if n.type == "GROUP" and n.node_tree.name == "O Background")
    assert world.name == material.name
    assert environment.image == color
    assert background.node_tree.name == "O Background"
    assert background.inputs["Light"].links[0].from_node == environment
    assert background.inputs["Color"].links[0].from_node == environment
    assert color.colorspace_settings.name == "Linear Rec.709"
    assert color.alpha_mode == "STRAIGHT"
    normal = layer.inputs["Normal Texture"].links[0].from_node.image
    assert normal.colorspace_settings.is_data and normal.packed_file
    assert [n.image for n in nodes if n.type == "TEX_IMAGE"] == [color, normal]
    assert all(n.extension == "REPEAT" for n in nodes if n.type == "TEX_IMAGE")
    assert shader.inputs["Normal"].links[0].from_socket == layer.outputs["Normal"]
    assert shader.inputs["Emission Color"].links[0].from_socket == layer.outputs["Emission"]
    assert bpy.context.view_layer.objects.active == obj
    assert normal.name.endswith("_normal.png")
    assert all(image.packed_file for image in bpy.data.images if image.name.endswith(("_color.exr", "_depth.exr")))
    graph = bpy.context.evaluated_depsgraph_get()
    mesh = obj.evaluated_get(graph).to_mesh()
    try:
        assert len(mesh.polygons) == 6 * 4 ** 7 and mesh.uv_layers.active
        assert mesh.materials[0].original == material
        assert all(face.material_index == 0 and face.use_smooth for face in mesh.polygons)
        assert "sharp_face" not in mesh.attributes
    finally:
        obj.evaluated_get(graph).to_mesh_clear()
    undo.assert_called_once_with("Convert to Panorama")


@pytest.mark.parametrize("shared", [False, True])
def test_panorama_preserves_hdr_pixels_color_space_and_alpha(source, artifacts, monkeypatch, shared):
    hdr = bpy.data.images.new("Original HDR", width=32, height=16, alpha=True, float_buffer=True)
    hdr.alpha_mode = "PREMUL"
    rgba = np.ones((16, 32, 4), np.float32)
    rgba[..., :3] = (4.0, 2.0, 0.5)
    rgba[..., 3] = 0.5
    hdr.pixels.foreach_set(rgba.ravel())
    source.data = hdr
    steps = start_panorama()
    if shared:
        other = source.copy()
        bpy.context.collection.objects.link(other)
        source.select_set(False)
        other.select_set(True)
        bpy.context.view_layer.objects.active = other
    source_name = source.name
    original_space, original_alpha = hdr.colorspace_settings.name, hdr.alpha_mode
    monkeypatch.setattr(panorama_feature, "push_edit_undo", Mock())
    finish_steps(resume_job(steps, artifacts))
    obj = bpy.data.objects[source_name]
    if shared:
        assert bpy.context.object == other and other.select_get() and not obj.select_get()
    color = next(n.image for n in obj.data.materials[0].node_tree.nodes if n.type == "TEX_IMAGE")
    assert color != hdr
    assert color.is_float and color.packed_file
    assert (color.colorspace_settings.name, color.alpha_mode) == (original_space, original_alpha)
    np.testing.assert_allclose(color.pixels[:], rgba.ravel(), atol=1e-6)
    assert (hdr.colorspace_settings.name, hdr.alpha_mode) == (original_space, original_alpha)
    library = artifacts.directory / "hdr-copy.blend"
    bpy.data.libraries.write(str(library), {color})
    with bpy.data.libraries.load(str(library)) as (saved, loaded):
        loaded.images = saved.images
    restored = loaded.images[0]
    assert restored.is_float
    assert (restored.colorspace_settings.name, restored.alpha_mode) == (original_space, original_alpha)
    np.testing.assert_allclose(restored.pixels[:], rgba.ravel(), atol=1e-6)


@pytest.mark.parametrize("failure", ["modifier", "depth_ratio", "depth_size", "stale", "missing_image", "world", "finalize"])
def test_failed_panorama_keeps_source_and_cleans_owned_data(source, artifacts, monkeypatch, failure):
    steps = start_panorama()
    previous_world = bpy.data.worlds.new("Existing World")
    bpy.context.scene.world = previous_world
    if failure == "modifier":
        monkeypatch.setattr(panorama_feature, "set_modifier_input", Mock(side_effect=RuntimeError("Failed modifier")))
    elif failure == "finalize":
        monkeypatch.setattr(panorama_feature, "finalize_object_result", Mock(side_effect=RuntimeError("Failed finalize")))
    elif failure == "world":
        from anyimage.common import panorama
        monkeypatch.setattr(panorama, "load_node_group", Mock(side_effect=RuntimeError("Failed world")))
    elif failure == "stale":
        bpy.context.collection.objects.unlink(source)
    elif failure == "missing_image":
        source.data = None
    else:
        width = 8 if failure == "depth_ratio" else 16
        write_float_exr(np.ones((8, width, 4), np.float32), artifacts.file("depth"))
    before = {name: set(getattr(bpy.data, name)) for name in ("images", "objects", "meshes", "materials", "worlds")}
    with pytest.raises((RuntimeError, ValueError), match="2:1" if failure == "depth_ratio" else None):
        finish_steps(resume_job(steps, artifacts))
    for name, values in before.items():
        assert set(getattr(bpy.data, name)) == values
    assert bpy.context.scene.world == previous_world


def test_panorama_conversion_undo_restores_empty(source, artifacts, monkeypatch):
    from anyimage.runtime import runtime

    monkeypatch.setattr(runtime, "can_submit", lambda: True)
    name = source.name
    image_name = source.data.name
    source.data.pack()
    original_space = source.data.colorspace_settings.name
    bpy.context.scene.world = bpy.data.worlds.new("Original World")
    bpy.context.preferences.edit.use_global_undo = True

    def call(name, parameters):
        yield 0.5, "Generating panorama"
        return artifacts

    with patch.object(runtime, "call", call):
        bpy.utils.register_class(panorama_feature.ToPanorama)
        try:
            bpy.ops.ed.undo_push(message="Before Panorama")
            source.data.alpha_mode = "CHANNEL_PACKED"
            source.data.pixels[0] = .25
            source.data.update()
            painted = image_rgba(source.data)
            assert bpy.ops.anyimage.to_panorama("EXEC_DEFAULT") == {"FINISHED"}
            assert bpy.data.objects[name].type == "MESH"
            world_name = bpy.context.scene.world.name
            assert world_name != "Original World"
            assert bpy.ops.ed.undo() == {"FINISHED"}
            assert bpy.context.scene.world.name == "Original World"
            assert bpy.data.objects[name].type == "EMPTY"
            assert (bpy.data.images[image_name].colorspace_settings.name,
                    bpy.data.images[image_name].alpha_mode) == (original_space, "CHANNEL_PACKED")
            np.testing.assert_array_equal(image_rgba(bpy.data.images[image_name]), painted)
            assert bpy.ops.ed.redo() == {"FINISHED"}
            assert bpy.context.scene.world.name == world_name
            assert bpy.data.objects[name].type == "MESH"
            assert not bpy.data.objects[name].children
        finally:
            bpy.utils.unregister_class(panorama_feature.ToPanorama)


def test_depth_mask_default_removes_background_dome(source, artifacts, monkeypatch):
    from anyimage.common.node import get_modifier_input, modifier_input_identifier

    rgba = np.ones((16, 32, 4), np.float32)
    rgba[..., :3] = 3
    rgba[:8, :, 3] = 0
    write_float_exr(rgba, artifacts.file("depth"))
    monkeypatch.setattr(panorama_feature, "push_edit_undo", Mock())
    finish_steps(resume_job(start_panorama(), artifacts))
    obj = bpy.context.object
    modifier = obj.modifiers[0]
    identifier = modifier_input_identifier(modifier.node_group, "Depth Mask")
    assert get_modifier_input(modifier, identifier) is True
    bend = modifier_input_identifier(modifier.node_group, "Horizon Bend")
    assert get_modifier_input(modifier, bend) == pytest.approx(-0.1)
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    positions = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", positions)
    radii = np.linalg.norm(positions.reshape(-1, 3), axis=1)
    assert np.isclose(radii, 3, atol=0.01).any()
    assert not np.isclose(radii, 500, atol=0.01).any()
    layer = next(node for node in obj.active_material.node_tree.nodes if node.type == "GROUP")
    image = layer.inputs["Normal Texture"].links[0].from_node.image
    normal = np.asarray(image.pixels[:]).reshape(16, 32, 4)
    np.testing.assert_allclose(normal[6, 4, :3], (128 / 255, 128 / 255, 1), atol=.02)
    np.testing.assert_allclose(normal[12, 16, :3], (128 / 255, 128 / 255, 1), atol=1e-6)
    assert normal[6, 16, 0] < .06
    assert np.all(normal[..., 3] == 1)
    with Image.open(BytesIO(image.packed_file.data)) as packed:
        np.testing.assert_array_equal(
            np.asarray(packed.convert("RGBA")), np.rint(normal[::-1] * 255).astype(np.uint8),
        )
