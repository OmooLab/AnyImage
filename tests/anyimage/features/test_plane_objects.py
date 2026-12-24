import bpy
import numpy as np
import pytest
from mathutils import Matrix, Vector

from anyimage.common import image as image_data
from anyimage.common import node
from anyimage.common.depth_geometry import camera_depth_values, depth_node_direction, reference_and_median_depth
from anyimage.common import conversion
from anyimage.features import to_depth_plane as plane_object
from anyimage.features.cutout import shape as cutout_shape
from tests.support.planes import surface
from tests.support.image_objects import _depth_image, _evaluated_positions
from nodes.O_AnyImage.O_AnyImage.geometry.o_depth_plane import ODepthPlane
from nodes.O_AnyImage.O_AnyImage.geometry.o_depth_relief import ODepthRelief


def test_build_plane_keeps_one_quad_and_generates_topology_in_geometry_nodes():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Source", width=4096, height=2048)
    source = bpy.data.objects.new("Source", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    source.empty_display_size = 2.0
    bpy.context.collection.objects.link(source)
    material = bpy.data.materials.new("Source.material")

    result = conversion.create_plane_object(
        bpy.context.view_layer,
        source,
        material,
        image_data.image_empty_bounds(source),
    )

    assert result["o_image_object"] is True
    assert "anyimage_mesh_shape" not in result
    assert len(result.data.vertices) == 4
    assert len(result.data.polygons) == 1
    assert all(polygon.use_smooth for polygon in result.data.polygons)
    assert cutout_shape.BALLOON_ATTRIBUTE_NAME not in result.data.attributes
    assert result.modifiers[0].node_group.name == "O Plane"
    evaluated = result.evaluated_get(bpy.context.evaluated_depsgraph_get())
    evaluated_mesh = evaluated.to_mesh()
    try:
        assert len(evaluated_mesh.polygons) > 0
        assert result.data.materials[0] == material
        assert evaluated_mesh.materials[0].original == material
        assert all(polygon.material_index == 0 for polygon in evaluated_mesh.polygons)
    finally:
        evaluated.to_mesh_clear()


def test_converted_planes_center_the_origin_without_moving_world_corners():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    saved = ODepthPlane.create_group()

    def create_source(name):
        image = bpy.data.images.new(name, width=200, height=100)
        source = bpy.data.objects.new(name, None)
        source.empty_display_type = "IMAGE"
        source.data = image
        source.empty_display_size = 2.0
        source.empty_image_offset = (0.25, -0.2)
        source.matrix_world = (
            Matrix.Translation((3.0, -2.0, 5.0))
            @ Matrix.Rotation(0.4, 4, "Z")
            @ Matrix.Diagonal((1.5, 0.75, 2.0, 1.0))
        )
        bpy.context.collection.objects.link(source)
        return source

    def assert_centered(result, bounds, source_matrix):
        x_min, x_max, y_min, y_max = bounds
        center = Vector(
            ((x_min + x_max) * 0.5, (y_min + y_max) * 0.5, 0.0)
        )
        assert np.allclose(
            tuple(result.matrix_world.translation),
            tuple(source_matrix @ center),
            atol=1e-6,
        )
        local = np.asarray([tuple(vertex.co) for vertex in result.data.vertices])
        assert np.allclose(local[:, [0, 2]].min(axis=0), (-1.0, -0.5), atol=1e-6)
        assert np.allclose(local[:, [0, 2]].max(axis=0), (1.0, 0.5), atol=1e-6)
        expected = sorted(
            tuple(source_matrix @ Vector((x, y, 0.0)))
            for x in (x_min, x_max)
            for y in (y_min, y_max)
        )
        actual = sorted(
            tuple(result.matrix_world @ vertex.co)
            for vertex in result.data.vertices
        )
        assert np.allclose(actual, expected, atol=1e-6)

    plane_source = create_source("Centered Plane")
    plane_bounds = image_data.image_empty_bounds(plane_source)
    plane_matrix = plane_source.matrix_world.copy()
    plane_material = bpy.data.materials.new("Centered Plane Material")
    plane = conversion.create_plane_object(
        bpy.context.view_layer,
        plane_source,
        plane_material,
        plane_bounds,
    )
    assert_centered(plane, plane_bounds, plane_matrix)
    assert plane["o_image_object"] is True
    assert "anyimage_mesh_shape" not in plane

    depth_source = create_source("Centered Depth Plane")
    depth_bounds = image_data.image_empty_bounds(depth_source)
    depth_matrix = depth_source.matrix_world.copy()
    depth_values = np.ones((2, 2, 3), dtype=np.float32)
    depth_image = _depth_image(depth_values, np.ones((2, 2), dtype=bool))
    depth_material = bpy.data.materials.new("Centered Depth Material")
    depth_plane = plane_object.create_depth_plane_object(
        bpy.context.view_layer,
        depth_source,
        depth_material,
        depth_image,
        ((0.5, 0.0, 0.5), (0.0, 0.5, 0.5), (0.0, 0.0, 1.0)),
        "DEPTH",
    )
    assert_centered(depth_plane, depth_bounds, depth_matrix)
    assert depth_plane["o_image_object"] is True
    assert "anyimage_mesh_shape" not in depth_plane
    depth_modifier = depth_plane.modifiers[0]
    assert depth_modifier.node_group == saved
    assert node.get_modifier_input(depth_modifier, node.modifier_input_identifier(saved, "Subdivide")) == 6
    assert saved.name == "O Depth Plane"
    uniform_scale = depth_modifier[
        node.modifier_input_identifier(
            depth_modifier.node_group,
            "Uniform Scale",
        )
    ]
    assert np.isclose(
        depth_modifier[node.modifier_input_identifier(saved, "Depth Limit")],
        0.5 * uniform_scale,
    )
    assert np.isclose(
        depth_modifier[
            node.modifier_input_identifier(
                depth_modifier.node_group,
                "Reference Depth",
            )
        ],
        uniform_scale,
    )


def test_relief_plane_builds_a_fixed_base_terrain_block():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ODepthRelief.create_group()
    image = bpy.data.images.new("Terrain", width=4, height=4)
    source = bpy.data.objects.new("Terrain", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    source.empty_display_size = 2.0
    bpy.context.collection.objects.link(source)
    material = bpy.data.materials.new("Terrain Material")
    depth_image = _depth_image(
        np.ones((4, 4, 3), dtype=np.float32),
        np.ones((4, 4), dtype=bool),
    )
    result = plane_object.create_depth_plane_object(
        bpy.context.view_layer,
        source,
        material,
        depth_image,
        ((1.5, 0.0, 1.5), (0.0, 1.5, 1.5), (0.0, 0.0, 1.0)),
        "RELIEF",
    )
    assert result["o_image_object"] is True
    assert "anyimage_mesh_shape" not in result
    assert result.modifiers[0].node_group.name == "O Depth Relief"
    modifier = result.modifiers[0]
    group = modifier.node_group
    assert node.get_modifier_input(modifier, node.modifier_input_identifier(group, "Subdivide")) == 6
    assert modifier[
        node.modifier_input_identifier(group, "Thickness")
    ] == 0.0
    assert modifier[
        node.modifier_input_identifier(group, "Depth Scale")
    ] == 0.5
    assert modifier[
        node.modifier_input_identifier(group, "Depth Offset")
    ] == 0.0

    def set_input(name, value):
        node.set_modifier_input(modifier, name, value)
        result.update_tag(refresh={"DATA"})
        bpy.context.view_layer.update()

    set_input("Subdivide", 2)
    set_input("Depth Scale", 0.0)
    set_input("Thickness", 0.1)
    set_input("Depth Offset", 0.0)
    baseline = _evaluated_positions(result)
    assert np.isclose(baseline[:, 1].min(), 0.0, atol=1e-6)
    assert np.isclose(baseline[:, 1].max(), 0.1, atol=1e-6)
    baseline_base = {
        (round(float(x), 6), round(float(y), 6))
        for x, y, z in baseline
        if np.isclose(y, 0.0, atol=1e-6)
    }

    evaluated = result.evaluated_get(bpy.context.evaluated_depsgraph_get())
    evaluated_mesh = evaluated.to_mesh()
    try:
        assert result.data.materials[0] == material
        assert evaluated_mesh.materials[0].original == material
        assert all(polygon.material_index == 0 for polygon in evaluated_mesh.polygons)
        assert "UVMap" in evaluated_mesh.uv_layers
    finally:
        evaluated.to_mesh_clear()

    set_input("Depth Scale", 1.0)
    set_input("Reference Depth", 1.2)
    outward = _evaluated_positions(result)
    assert np.isclose(outward[:, 1].min(), -0.2, atol=1e-6)
    assert np.isclose(outward[:, 1].max(), 0.1, atol=1e-5)
    outward_base = {
        (round(float(x), 6), round(float(y), 6))
        for x, y, z in outward
        if np.isclose(y, 0.0, atol=1e-6)
    }
    assert outward_base == baseline_base
    y_levels = np.unique(np.round(outward[:, 1], 6))
    assert len(y_levels) >= 4
    assert np.allclose(np.diff(y_levels), np.diff(y_levels)[0], atol=1e-5)

    set_input("Reference Depth", 0.95)
    inward = _evaluated_positions(result)
    assert np.isclose(inward[:, 1].min(), 0.0, atol=1e-6)
    assert np.isclose(inward[:, 1].max(), 0.1, atol=1e-5)

    set_input("Reference Depth", 0.0)
    limited = _evaluated_positions(result)
    assert np.isclose(limited[:, 1].min(), 0.0, atol=1e-6)
    assert np.isclose(limited[:, 1].max(), 0.1, atol=1e-5)

    set_input("Reference Depth", 1.3)
    outward_beyond_thickness = _evaluated_positions(result)
    assert np.isclose(outward_beyond_thickness[:, 1].max(), 0.1, atol=1e-5)

    set_input("Thickness", 0.0)
    set_input("Reference Depth", 1.2)
    sheet = _evaluated_positions(result)
    assert np.isfinite(sheet).all()
    set_input("Reference Depth", 0.8)
    assert np.allclose(_evaluated_positions(result)[:, 1], 0.0, atol=1e-5)


def test_relief_plane_initializes_a_fitted_depth_direction():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ODepthRelief.create_group()
    image = bpy.data.images.new("Sloped Relief", width=5, height=3)
    source = bpy.data.objects.new("Sloped Relief", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    source.empty_display_size = 2.0
    bpy.context.collection.objects.link(source)
    bounds = image_data.image_empty_bounds(source)
    x = bounds[0] + (np.arange(5) + 0.5) / 5 * (bounds[1] - bounds[0])
    y = bounds[3] - (np.arange(3) + 0.5) / 3 * (bounds[3] - bounds[2])
    xx, yy = np.meshgrid(x, y)
    depth = 2.0 + 0.2 * xx + 0.1 * yy
    depth_image = _depth_image(
        np.repeat(depth[..., None], 3, axis=2),
        np.ones(depth.shape, dtype=bool),
    )
    intrinsics = ((2.0, 0.0, 2.0), (0.0, 2.0, 1.0), (0.0, 0.0, 1.0))
    result = plane_object.create_depth_plane_object(
        bpy.context.view_layer,
        source,
        bpy.data.materials.new("Sloped Relief Material"),
        depth_image,
        intrinsics,
        "RELIEF",
    )
    modifier = result.modifiers[0]
    direction = modifier[
        node.modifier_input_identifier(modifier.node_group, "Depth Direction")
    ]
    uniform_scale = modifier[
        node.modifier_input_identifier(modifier.node_group, "Uniform Scale")
    ]
    canonical = np.asarray((0.2 * uniform_scale, 1.0, -0.1 * uniform_scale))
    expected = np.asarray(depth_node_direction(canonical))
    expected /= np.linalg.norm(expected)
    np.testing.assert_allclose(direction, expected, atol=1e-6)


def test_conversion_preserves_offset_world_placement_and_initializes_inputs(surface, monkeypatch):
    obj, _, _, inputs, image = surface
    group = obj.modifiers[0].node_group
    monkeypatch.setattr(conversion, "load_node_group", lambda name: group)
    source = bpy.data.objects.new("Offset Image", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    source.empty_display_size = 4
    source.empty_image_offset = (-0.2, -0.8)
    source.matrix_world = Matrix.Translation((3, -2, 5)) @ Matrix.Rotation(0.7, 4, "Y") @ Matrix.Diagonal((2, 3, 1, 1))
    bpy.context.collection.objects.link(source)
    bounds = image_data.image_empty_bounds(source)
    matrix = source.matrix_world.copy()
    material = bpy.data.materials.new("Conversion")
    intrinsics = ((4, 0, 5), (0, 4, 3), (0, 0, 1))
    result = plane_object.create_depth_plane_object(
        bpy.context.view_layer, source, material, image, intrinsics, "DEPTH")
    assert result.name == "Offset Image"
    assert result["o_image_object"] is True
    assert "anyimage_mesh_shape" not in result
    assert bpy.context.view_layer.objects.active == result
    expected = sorted(tuple(matrix @ Vector((x, y, 0)))
                      for x in bounds[:2] for y in bounds[2:])
    actual = sorted(tuple(result.matrix_world @ v.co) for v in result.data.vertices)
    np.testing.assert_allclose(actual, expected, atol=1e-6)
    center = matrix @ Vector(((bounds[0] + bounds[1]) / 2, (bounds[2] + bounds[3]) / 2, 0))
    np.testing.assert_allclose(result.matrix_world.translation, center, atol=1e-6)
    modifier = result.modifiers[0]
    assert modifier[inputs["Thickness"].identifier] == 0
    assert modifier[inputs["Depth Image"].identifier] == image
    assert modifier[inputs["Depth Mask"].identifier] is True
    depth, valid = camera_depth_values(image_data.image_rgba(image))
    reference, _ = reference_and_median_depth(depth[valid])
    assert modifier[inputs["Reference Depth"].identifier] == pytest.approx(
        reference * modifier[inputs["Uniform Scale"].identifier])
    assert result.data.materials[0] == material


def test_failed_modifier_initialization_removes_partial_object(surface, monkeypatch):
    obj, _, _, _, image = surface
    monkeypatch.setattr(conversion, "load_node_group", lambda name: obj.modifiers[0].node_group)
    source = bpy.data.objects.new("Source", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    bpy.context.collection.objects.link(source)
    material = bpy.data.materials.new("Unused")
    before_objects, before_meshes = set(bpy.data.objects), set(bpy.data.meshes)

    def fail(*args):
        raise RuntimeError("input failed")

    monkeypatch.setattr(conversion, "set_modifier_input", fail)
    intrinsics = ((4, 0, 5), (0, 4, 3), (0, 0, 1))
    with pytest.raises(RuntimeError, match="input failed"):
        plane_object.create_depth_plane_object(bpy.context.view_layer, source, material, image, intrinsics, "DEPTH")
    assert set(bpy.data.objects) == before_objects
    assert set(bpy.data.meshes) == before_meshes
    assert material.users == 0
