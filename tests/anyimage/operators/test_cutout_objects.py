from anyimage.common import geometry_image
from anyimage.common.depth_geometry import DEPTH_LIMIT_MEDIAN_FACTOR

from unittest.mock import patch
import bpy
import numpy as np
import pytest
from mathutils import Vector


from anyimage.common.color_image import create_material_color_image
from anyimage.common import image as image_data
from anyimage.common import material as material_data
from anyimage.common import node
from anyimage.common.selection import ImageEditWarning, SelectionPath
from anyimage.operators.cutout_tool import geometry as cutout_geometry
from anyimage.operators.cutout_tool import object as cutout_main
from anyimage.operators.cutout_tool import shape as cutout_shape
from anyimage.operators.cutout_tool.boundary_padding import pad_cutout_images
from anyimage.server.geometry.prediction_artifacts import (
    GeometryFrame, write_depth_texture,
)
from tests.support.image_objects import _create_cutout_shape, _depth_image, _evaluated_positions, _group_node


def test_depth_result_image_loads_camera_exr_and_keeps_data_name(tmp_path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    source_image = bpy.data.images.new("Source.png", width=2, height=2)
    source = bpy.data.objects.new("Source", None)
    source.data = source_image
    points = np.arange(12, dtype=np.float32).reshape((2, 2, 3))
    validity = np.asarray(((1.0, 0.0), (0.5, 1.0)), dtype=np.float32)
    frame = GeometryFrame(
        depth=points[..., 2].copy(),
        validity=validity,
        intrinsics=np.eye(3, dtype=np.float32),
        points=points,
    )
    path = tmp_path / "depth.exr"
    alpha = np.asarray(((0.8, 1.0), (0.75, 0.0)), dtype=np.float32)
    write_depth_texture(frame, path, alpha=alpha)

    image = geometry_image.load_depth_result_image(path, geometry_image.depth_data_name(source))

    packed = np.empty(16, dtype=np.float32)
    image.pixels.foreach_get(packed)
    packed = np.flipud(packed.reshape((2, 2, 4)))
    assert np.array_equal(packed[..., :3], points)
    assert np.array_equal(packed[..., 3], alpha * validity)
    camera_depth, valid = geometry_image.camera_depth_values(image_data.image_rgba(image))
    np.testing.assert_array_equal(camera_depth, points[..., 2])
    np.testing.assert_array_equal(
        valid,
        alpha * validity > geometry_image.DEPTH_ALPHA_THRESHOLD,
    )
    assert image.alpha_mode == "CHANNEL_PACKED"
    assert image.colorspace_settings.is_data
    assert image.name == "Source_depth.exr"


def test_cutout_depth_result_keeps_the_single_server_image(tmp_path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    source_image = bpy.data.images.new("Source.png", width=2, height=2)
    source = bpy.data.objects.new("Source", None)
    source.data = source_image
    points = np.arange(12, dtype=np.float32).reshape((2, 2, 3))
    frame = GeometryFrame(
        depth=points[..., 2],
        validity=np.ones((2, 2), dtype=np.float32),
        intrinsics=np.eye(3, dtype=np.float32),
        points=points,
    )
    path = tmp_path / "depth.exr"
    write_depth_texture(frame, path, alpha=np.ones((2, 2)))

    image = geometry_image.load_depth_result_image(path, geometry_image.depth_data_name(source))

    assert tuple(image.size) == (2, 2)
    camera_depth, valid = geometry_image.camera_depth_values(image_data.image_rgba(image))
    np.testing.assert_array_equal(camera_depth, points[..., 2])
    assert valid.all()


def test_depth_texture_keeps_points_outside_positive_validity(tmp_path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    source_image = bpy.data.images.new("Source.png", width=2, height=1)
    source = bpy.data.objects.new("Source", None)
    source.data = source_image
    frame = GeometryFrame(
        depth=np.asarray(((2.0, 7.0),), dtype=np.float32),
        points=np.asarray((((-1.0, 3.0, 2.0), (4.0, -2.0, 7.0)),), dtype=np.float32),
        validity=np.asarray(((1.0, 0.0),), dtype=np.float32),
        intrinsics=np.eye(3, dtype=np.float32),
    )
    path = tmp_path / "depth.exr"
    write_depth_texture(frame, path, alpha=np.ones_like(frame.validity))

    image = geometry_image.load_depth_result_image(path, geometry_image.depth_data_name(source))

    packed = np.empty(8, dtype=np.float32)
    image.pixels.foreach_get(packed)
    packed = packed.reshape((1, 2, 4))
    assert np.array_equal(packed[..., :3], frame.points)
    assert np.array_equal(packed[..., 3], frame.validity)


def test_balloon_build_starts_from_the_unified_single_sheet():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Balloon Sheet", width=64, height=64, alpha=True)
    source = bpy.data.objects.new("Balloon Sheet", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    source.empty_display_size = 2.0
    bpy.context.collection.objects.link(source)
    result = _create_cutout_shape(
        source,
        "SOLID",
        0.1,
    )

    assert all(abs(vertex.co.y) < 1e-8 for vertex in result.data.vertices)
    assert len(result.data.vertices) > 4
    assert len(result.data.polygons) > 1
    assert cutout_shape.BALLOON_ATTRIBUTE_NAME in result.data.attributes
    profile_attribute = result.data.attributes[cutout_shape.BALLOON_ATTRIBUTE_NAME]
    assert profile_attribute.data_type == "FLOAT"
    assert profile_attribute.domain == "POINT"
    profile = np.empty(len(result.data.vertices), dtype=np.float32)
    profile_attribute.data.foreach_get("value", profile)
    assert profile.min() == 0.0 and profile.max() > 0.0
    material_tree = result.data.materials[0].node_tree
    assert not any(node.bl_idname == "ShaderNodeAttribute" for node in material_tree.nodes)
    image_layer = _group_node(material_data.load_node_group(material_data.IMAGE_MATERIAL_NODE_GROUP_NAME), material_tree)
    assert not image_layer.inputs["Normal Scale"].is_linked
    assert image_layer.inputs["Normal Scale"].default_value == 1.0
    assert result.modifiers[0].node_group.name == cutout_shape.CUTOUT_NODE_GROUP_NAMES["SOLID"]
    inward = result.matrix_world.to_3x3() @ Vector((0.0, 1.0, 0.0))
    assert np.allclose(tuple(inward), (0.0, 0.0, -1.0), atol=1e-6)


@pytest.mark.parametrize("gesture", ("LASSO", "POLYLINE"))
def test_depth_surface_object_evaluates(gesture):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Surface", width=64, height=64)
    source = bpy.data.objects.new("Surface", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    source.empty_display_size = 2.0
    bpy.context.collection.objects.link(source)
    size = 8
    depth = np.ones((size, size), dtype=np.float32)
    x, y = np.meshgrid(np.arange(size), np.arange(size))
    intrinsics = np.asarray(
        ((8.0, 0.0, 3.5), (0.0, 8.0, 3.5), (0.0, 0.0, 1.0)),
        dtype=np.float32,
    )
    points = np.empty((size, size, 3), dtype=np.float32)
    points[..., 0] = (x - intrinsics[0, 2]) / intrinsics[0, 0] * depth
    points[..., 1] = (y - intrinsics[1, 2]) / intrinsics[1, 1] * depth
    points[..., 2] = depth
    valid = np.ones((size, size), dtype=bool)
    depth_image = _depth_image(points, valid)

    result = _create_cutout_shape(
        source,
        "DEPTH_SOLID",
        0.25,
        depth_image=depth_image,
        intrinsics=intrinsics,
        gesture=gesture,
    )

    assert all(abs(vertex.co.y) < 1e-8 for vertex in result.data.vertices)
    assert cutout_shape.BALLOON_ATTRIBUTE_NAME in result.data.attributes
    modifier = result.modifiers[0]
    assert modifier.node_group.name == cutout_shape.CUTOUT_NODE_GROUP_NAMES["DEPTH_SOLID"]
    layer = _group_node(material_data.load_node_group(material_data.IMAGE_MATERIAL_NODE_GROUP_NAME), result.data.materials[0].node_tree)
    assert layer.inputs["Object Space"].default_value is False
    assert modifier_value(modifier, node.modifier_input_identifier(modifier.node_group, "Mode")) == (1 if gesture == "POLYLINE" else 0)
    assert modifier_value(modifier, node.modifier_input_identifier(modifier.node_group, "Thickness", subtype="DISTANCE")) == pytest.approx(0.1)
    assert modifier_value(modifier, node.modifier_input_identifier(modifier.node_group, "Thickness", subtype="NONE")) == 1.0
    node.set_modifier_input(modifier, "Thickness", 0.0, subtype="DISTANCE")
    for name, value in (("Mode", 1), ("Front Inflation", 0.0)):
        node.set_modifier_input(modifier, name, value)
    scale_id = node.modifier_input_identifier(
        modifier.node_group,
        "Uniform Scale",
    )
    reference_id = node.modifier_input_identifier(
        modifier.node_group,
        "Reference Depth",
    )
    # The Depth texture holds a constant unit camera depth.
    assert modifier_value(modifier, reference_id) == pytest.approx(
        modifier_value(modifier, scale_id)
    )
    assert modifier_value(
        modifier,
        node.modifier_input_identifier(modifier.node_group, "Depth Limit"),
    ) == pytest.approx(
        (DEPTH_LIMIT_MEDIAN_FACTOR - 1.0)
        * modifier_value(modifier, scale_id)
    )
    node.set_modifier_input(modifier, "Boundary Smooth", 0)
    result.update_tag(refresh={"DATA"})
    bpy.context.view_layer.update()
    evaluated = result.evaluated_get(bpy.context.evaluated_depsgraph_get())
    baseline_mesh = evaluated.to_mesh()
    try:
        baseline_y = np.asarray([vertex.co.y for vertex in baseline_mesh.vertices])
        baseline_min = baseline_y.min()
        baseline_max = baseline_y.max()
        island_normal = np.asarray([vertex.normal[:] for vertex in baseline_mesh.vertices]).sum(axis=0)
        island_normal /= np.linalg.norm(island_normal)
    finally:
        evaluated.to_mesh_clear()

    node.set_modifier_input(modifier, "Thickness", 1.0, subtype="DISTANCE")
    result.update_tag(refresh={"DATA"})
    bpy.context.view_layer.update()
    evaluated = result.evaluated_get(bpy.context.evaluated_depsgraph_get())
    evaluated_mesh = evaluated.to_mesh()
    try:
        assert len(evaluated_mesh.polygons) > 0
        y = np.asarray([vertex.co.y for vertex in evaluated_mesh.vertices])
        assert np.isclose(y.min(), baseline_min, atol=1e-5)
        # Default Normal Bias extrudes along the island normal, including its tilt.
        assert np.isclose(y.max(), baseline_max - island_normal[1], atol=2e-4)
    finally:
        evaluated.to_mesh_clear()

def test_depth_surface_keeps_continuous_points_across_zero_validity_edge():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Surface", width=64, height=64)
    source = bpy.data.objects.new("Surface", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    source.empty_display_size = 2.0
    bpy.context.collection.objects.link(source)
    size = 8
    depth = np.ones((size, size), dtype=np.float32)
    x, y = np.meshgrid(np.arange(size), np.arange(size))
    intrinsics = np.asarray(
        ((8.0, 0.0, 3.5), (0.0, 8.0, 3.5), (0.0, 0.0, 1.0)),
        dtype=np.float32,
    )
    points = np.empty((size, size, 3), dtype=np.float32)
    points[..., 0] = (x - intrinsics[0, 2]) / intrinsics[0, 0] * depth
    points[..., 1] = (y - intrinsics[1, 2]) / intrinsics[1, 1] * depth
    points[..., 2] = depth
    validity = np.ones((size, size), dtype=bool)
    validity[[0, -1], :] = False
    validity[:, [0, -1]] = False

    result = _create_cutout_shape(
        source,
        "DEPTH_SOLID",
        0.1,
        depth_image=_depth_image(points, validity),
        intrinsics=intrinsics,
    )
    modifier = result.modifiers[0]
    node.set_modifier_input(modifier, "Thickness", 0.0)
    result.update_tag(refresh={"DATA"})
    bpy.context.view_layer.update()
    positions = _evaluated_positions(result)

    assert np.isfinite(positions).all()
    assert np.ptp(positions[:, 0]) > 1.5
    assert np.ptp(positions[:, 2]) > 0.75
    assert np.ptp(positions[:, 1]) < 1e-4


@pytest.mark.parametrize("gesture", ("LASSO", "POLYLINE"))
def test_depth_symmetry_uses_metric_plane_inputs(gesture):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Depth Symmetry", width=100, height=100, alpha=True)
    source = bpy.data.objects.new("Depth Symmetry", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    source.empty_display_size = 2.0
    bpy.context.collection.objects.link(source)
    crop_bounds = (50, 20, 90, 80)
    local_bounds = cutout_geometry.crop_plane_bounds(
        source,
        crop_bounds,
        (100, 100),
    )
    y, x = np.indices((61, 41), dtype=np.float32)
    normalized_x = x / 40.0 * 2.0 - 1.0
    normalized_y = y / 60.0 * 2.0 - 1.0
    points = np.zeros((61, 41, 3), dtype=np.float32)
    points[..., 0] = normalized_x
    points[..., 1] = normalized_y
    points[..., 2] = 2.0 + normalized_x * 0.15 - normalized_y * 0.1
    points[27:34, 17:24, 2] -= 0.25
    intrinsics = np.asarray(
        ((50.0, 0.0, 20.0), (0.0, 50.0, 30.0), (0.0, 0.0, 1.0)),
        dtype=np.float32,
    )
    valid = np.ones((61, 41), dtype=bool)
    depth_image = _depth_image(points, valid)

    selection_values = np.ones((60, 40), dtype=np.float32)
    selection_values[:, :2] = 0.0
    result = _create_cutout_shape(
        source,
        "DEPTH_SYMMETRY",
        0.1,
        depth_image=depth_image,
        intrinsics=intrinsics,
        bounds=crop_bounds,
        selection_values=selection_values,
        gesture=gesture,
    )

    assert all(abs(vertex.co.y) < 1e-8 for vertex in result.data.vertices)
    assert cutout_shape.BALLOON_ATTRIBUTE_NAME in result.data.attributes
    assert {obj.name for obj in bpy.context.scene.objects} == {
        source.name,
        result.name,
    }
    assert len(result.modifiers) == 2
    modifier, symmetry = result.modifiers
    assert modifier.node_group.name == "O Depth Cutout"
    assert symmetry.node_group.name == "O Cutout Symmetry"
    layer = _group_node(material_data.load_node_group(material_data.IMAGE_MATERIAL_NODE_GROUP_NAME), result.data.materials[0].node_tree)
    assert layer.inputs["Object Space"].default_value is False
    assert not modifier.show_group_selector and not symmetry.show_group_selector

    def value(modifier, name, subtype=None):
        return modifier_value(modifier, node.modifier_input_identifier(
            modifier.node_group, name, subtype=subtype))

    assert value(modifier, "Mode") == (1 if gesture == "POLYLINE" else 0)
    assert value(modifier, "Thickness", "NONE") == 1.0
    assert value(modifier, "Thickness", "DISTANCE") == pytest.approx(0.1)
    assert value(modifier, "Front Inflation") == 0.0
    assert next(
        socket.default_value for socket in modifier.node_group.interface.items_tree
        if socket.item_type == "SOCKET" and socket.name == "Front Inflation"
    ) == pytest.approx(0.2)
    initialized = {
        "Mode", "Thickness", "Front Inflation", "Depth Scale", "Uniform Scale", "Reference Depth", "Depth Limit", "Depth Image",
    }
    for socket in modifier.node_group.interface.items_tree:
        if (socket.item_type == "SOCKET" and socket.in_out == "INPUT"
                and socket.name not in initialized
                and socket.socket_type in {"NodeSocketFloat", "NodeSocketInt"}):
            assert modifier_value(modifier, socket.identifier) == pytest.approx(socket.default_value)
    assert isinstance(value(modifier, "Depth Image"), bpy.types.Image)
    assert value(modifier, "Uniform Scale") > 0
    assert value(modifier, "Reference Depth") > 0
    reference_mask = cutout_geometry.build_reference_mask(
        selection_values, depth_image.size, cutout_geometry.CUTOUT_ALPHA_THRESHOLD,
    )
    model_reference = value(modifier, "Reference Depth") / value(modifier, "Uniform Scale")
    depth, valid = geometry_image.camera_depth_values(image_data.image_rgba(depth_image))
    model_median = np.median(depth[valid & reference_mask])
    expected_limit = max(
        (
            DEPTH_LIMIT_MEDIAN_FACTOR
            * model_median
            - model_reference
        )
        * value(modifier, "Uniform Scale"),
        0.0,
    )
    assert value(modifier, "Depth Limit") == pytest.approx(expected_limit)
    assert not np.allclose(value(symmetry, "Direction"), (0, 1, 0))
    crop_center = Vector(((local_bounds[0] + local_bounds[1]) / 2,
                          (local_bounds[2] + local_bounds[3]) / 2, 0))
    np.testing.assert_allclose(result.matrix_world.translation, source.matrix_world @ crop_center, atol=1e-5)
    from scipy.spatial import cKDTree
    positions = _evaluated_positions(result)
    assert len(positions) and np.isfinite(positions).all()
    assert cKDTree(positions).query(positions * (-1, 1, 1))[0].max() < 1e-5
    # Both modes preserve symmetric geometry after changing the menu.
    node.set_modifier_input(modifier, "Mode", 0 if gesture == "POLYLINE" else 1)
    result.update_tag(refresh={"DATA"})
    bpy.context.view_layer.update()
    changed = _evaluated_positions(result)
    assert len(changed) and np.isfinite(changed).all()
    assert cKDTree(changed).query(changed * (-1, 1, 1))[0].max() < 1e-5


@pytest.mark.parametrize("float_buffer", (False, True))
def test_boundary_padding_preserves_independent_blender_image_interpretation(float_buffer, tmp_path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    source = bpy.data.images.new(
        "Padding Source", width=9, height=9, alpha=True, float_buffer=float_buffer
    )
    bpy.context.scene.view_settings.view_transform = "Standard"
    source.alpha_mode = "CHANNEL_PACKED"
    values = np.zeros((9, 9, 4), dtype=np.float32)
    values[2:7, 2:7] = (4.0 if float_buffer else 0.25, 0.5, 0.75, 0.6)
    source.pixels.foreach_set(np.flipud(values).ravel())
    original = image_data.image_rgba(source)
    rgba = image_data.image_rgba(source)
    pad_cutout_images(rgba, None, None, rgba[..., 3] >= 0.5, 2.0)
    padded = create_material_color_image(source, rgba=rgba)
    try:
        library = str(tmp_path / "cutout.blend")
        bpy.data.libraries.write(library, {padded})
        with bpy.data.libraries.load(library) as (saved, restored):
            restored.images = saved.images
        restored_image = restored.images[0]
        try:
            np.testing.assert_allclose(image_data.image_rgba(restored_image)[1, 4], original[4, 4], atol=1e-6)
        finally:
            bpy.data.images.remove(restored_image)
        np.testing.assert_array_equal(image_data.image_rgba(source), original)
        assert padded.file_format == ("OPEN_EXR" if float_buffer else "PNG")
        assert padded.alpha_mode == ("CHANNEL_PACKED" if float_buffer else "STRAIGHT") and padded.packed_file
    finally:
        bpy.data.images.remove(padded)
        bpy.data.images.remove(source)


def test_local_cutout_selection_matches_uint8_tenth_alpha_boundary():
    top_down = np.ones((4, 4, 4), dtype=np.float32)
    top_down[1, 1, 3] = 25.0 / 255.0
    top_down[1, 2, 3] = 26.0 / 255.0
    path = SelectionPath(points=((0, 0), (4, 0), (4, 4), (0, 4)))
    selection = cutout_geometry.cutout_selection_mask(top_down, path)

    assert selection.values[1, 1] <= cutout_geometry.CUTOUT_ALPHA_THRESHOLD
    assert selection.values[1, 2] > 0.1
    top_down[..., 3] = 0
    with pytest.raises(ImageEditWarning, match="no visible image pixels"):
        cutout_geometry.cutout_selection_mask(top_down, path)


def test_local_cutout_builds_from_blender_image_pixels_without_a_job():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Local Cutout", width=64, height=48, alpha=True)
    source_rgba = np.ones((48, 64, 4), dtype=np.float32)
    source_rgba[:, :, 3] = np.linspace(0.25, 1.0, 48, dtype=np.float32)[:, None]
    image.pixels.foreach_set(np.flipud(source_rgba).ravel())
    source = bpy.data.objects.new("Local Cutout", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    bpy.context.collection.objects.link(source)
    source.select_set(True)
    bpy.context.view_layer.objects.active = source
    selection_path = SelectionPath(
        points=((-8, 8), (72, 8), (72, 40), (-8, 40)),
    )
    source_bounds = image_data.image_empty_bounds(source)

    with patch.object(
        image_data,
        "image_rgba",
        wraps=image_data.image_rgba,
    ) as read_rgba:
        rgba = image_data.image_rgba(image)
        selection_mask = cutout_geometry.cutout_selection_mask(rgba, selection_path, alpha_threshold=0.5)
        cutout_main.create_cutout_shape(
            bpy.context,
            cutout_main.CutoutSource.capture(bpy.context, source, selection_mask.bounds, rgba),
            "FLAT",
            0.1,
            selection_mask,
            alpha_threshold=0.5,
            boundary_padding=0.0,
        )

    read_rgba.assert_called_once_with(image)

    result = bpy.context.view_layer.objects.active
    assert result is not source
    assert result.type == "MESH"
    assert result["o_image_object"] is True
    assert "anyimage_mesh_shape" not in result
    modifier = result.modifiers[0]
    assert modifier.node_group.name == cutout_shape.CUTOUT_NODE_GROUP_NAMES["FLAT"]
    assert len(result.data.vertices) > 4
    assert len(result.data.polygons) > 1
    assert all(polygon.use_smooth for polygon in result.data.polygons)
    assert all(abs(vertex.co.y) < 1e-8 for vertex in result.data.vertices)
    assert cutout_shape.BALLOON_ATTRIBUTE_NAME in result.data.attributes
    source_inverse = source.matrix_world.inverted()
    source_x = [
        (source_inverse @ (result.matrix_world @ vertex.co)).x
        for vertex in result.data.vertices
    ]
    assert min(source_x) >= source_bounds[0]
    assert max(source_x) <= source_bounds[1]
    assert bpy.data.objects.get(source.name) is source
    assert result.data.materials[0].node_tree is not None
    color_texture = next(
        node
        for node in result.data.materials[0].node_tree.nodes
        if node.bl_idname == "ShaderNodeTexImage"
    )
    assert color_texture.image is not image
    assert tuple(color_texture.image.size) == (64, 36)
    copied = np.empty(36 * 64 * 4, dtype=np.float32)
    color_texture.image.pixels.foreach_get(copied)
    copied = copied.reshape((36, 64, 4))
    assert np.all(copied[:, :, :3] > 1.0)
    left, top, right, bottom = selection_mask.bounds
    assert np.allclose(
        copied[:, :, 3],
        np.flipud(rgba[top:bottom, left:right, 3]).astype(np.float16),
    )


def modifier_value(modifier, identifier):
    """Read modifier values through the runtime's socket API."""
    inputs = node._modifier_input_slots(modifier)
    if inputs is None:
        return modifier[identifier]
    slot = getattr(inputs, identifier)
    prop = slot.bl_rna.properties["value"]
    if prop.type == "ENUM":
        return list(prop.enum_items.keys()).index(slot.value)
    return slot.value


def test_job_creates_cutout_after_source_is_deleted(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from anyimage.operators.cutout_tool import ai_operators
    from anyimage.common.image_input import cleanup_image_input
    from PIL import Image

    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Crop source", 32, 32, alpha=True)
    image.pixels.foreach_set(np.tile(np.array([.5, .2, .1, 1], np.float32), 32 * 32))
    owner = bpy.data.objects.new("Cutout placement", None)
    owner.empty_display_type = "IMAGE"
    owner.data = image
    owner.location = (2, 3, 4)
    bpy.context.collection.objects.link(owner)
    bpy.context.view_layer.update()
    op = SimpleNamespace(_source_image=image, _source_object=owner, _input_rgba=image_data.image_rgba(image),
                         _selection=cutout_geometry.cutout_selection_mask(image_data.image_rgba(image),
                             SelectionPath(((4, 4), (28, 4), (28, 28), (4, 28)))),
                         shape="FLAT", edge_length=.1, alpha_threshold=.25, fine_outline=False,
                         boundary_padding=0, gesture="LASSO", report=lambda *_: None)
    monkeypatch.setattr(ai_operators, "geometry_job_parameters", lambda _: {})
    monkeypatch.setattr(image_data, "pixel_digest", lambda _: pytest.fail("Cutout scanned the image for validation"))
    origin = next(area for area in bpy.context.screen.areas if area.type == "VIEW_3D")
    other = next(area for area in bpy.context.screen.areas if area.type == "PROPERTIES")
    other.type = "VIEW_3D"
    with bpy.context.temp_override(area=origin):
        op._window, op._area, op._region = bpy.context.window, origin, bpy.context.region
        ai_operators.CutoutSelectionToShape.request(op, bpy.context)
    assert origin.spaces.active.shading.type == "SOLID"
    try:
        bpy.data.objects.remove(owner, do_unlink=True)
        bpy.data.images.remove(image)
        normal = tmp_path / "normal.png"
        Image.new("RGB", (24, 24), (128, 128, 255)).save(normal)
        bpy.ops.ed.undo_push(message="Source deleted")
        with bpy.context.temp_override(area=other):
            with ai_operators.JobOperator._response_context(op, bpy.context) as context:
                ai_operators.CutoutSelectionToShape.response(op, context, SimpleNamespace(file=lambda _: normal))
            assert other.spaces.active.shading.type == "SOLID"
            assert origin.spaces.active.shading.type == "MATERIAL"
        obj = bpy.context.view_layer.objects.active
        assert obj.type == "MESH" and obj.active_material.name == "Crop source"
        np.testing.assert_allclose(obj.matrix_world.translation, (2, 3, 4), atol=.1)
        assert bpy.ops.ed.undo() == {"FINISHED"}
        assert "Cutout placement" not in bpy.data.objects
    finally:
        cleanup_image_input(op._input_path)
