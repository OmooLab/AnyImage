from anyimage.common import depth_geometry
from anyimage.common.depth_geometry import DEPTH_LIMIT_MEDIAN_FACTOR

from unittest.mock import Mock, patch
import anyimage
import bpy
from anyimage.common.image import crop_plane_bounds, image_empty_bounds
import numpy as np
import pytest
from mathutils import Vector


from anyimage.common.color_image import color_compensation, create_material_color_image
from anyimage.common import image as image_data
from anyimage.common import material as material_data
from anyimage.common import node
from anyimage.common.selection import ImageEditWarning, SelectionPath
from anyimage.features.cutout import geometry as cutout_geometry
from anyimage.features.cutout import object as cutout_main
from anyimage.features.cutout import shape as cutout_shape
from anyimage.features.cutout.boundary_padding import pad_cutout_images
from anyimage.server.geometry.prediction_artifacts import write_depth_texture
from tests.support.image_objects import _create_cutout_shape, _depth_image, _evaluated_positions, _group_node


@pytest.mark.parametrize(("validity", "alpha"), [
    ([[1, 0], [0.5, 1]], [[0.8, 1], [0.75, 0]]),
    ([[1, 1], [1, 1]], [[1, 1], [1, 1]]),
    ([[1, 0]], [[1, 1]]),
])
def test_depth_result_preserves_camera_points_and_validity(tmp_path, validity, alpha):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    validity = np.asarray(validity, dtype=np.float32)
    alpha = np.asarray(alpha, dtype=np.float32)
    height, width = validity.shape
    source = bpy.data.objects.new("Source", None)
    source.data = bpy.data.images.new("Source.png", width=width, height=height)
    points = np.arange(validity.size * 3, dtype=np.float32).reshape(height, width, 3)
    points[..., 0] -= 1
    frame = {"points": points, "mask": validity, "depth": points[..., 2]}
    path = tmp_path / "depth.exr"
    write_depth_texture(frame, path, alpha=alpha)
    image = depth_geometry.load_geometry_image(
        path, depth_geometry.depth_data_name(source), packed_alpha=True, pack=False,
    )
    assert tuple(image.size) == (width, height)
    pixels = image_data.image_rgba(image)
    np.testing.assert_array_equal(pixels[..., :3], points)
    np.testing.assert_array_equal(pixels[..., 3], alpha * validity)
    camera_depth, valid = depth_geometry.camera_depth_values(pixels)
    np.testing.assert_array_equal(camera_depth, points[..., 2])
    np.testing.assert_array_equal(valid, alpha * validity > depth_geometry.DEPTH_ALPHA_THRESHOLD)
    assert image.alpha_mode == "CHANNEL_PACKED"
    assert image.colorspace_settings.is_data
    assert image.name == "Source_depth.exr"


def cutout_source(name, size=64):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    source = bpy.data.objects.new(name, None)
    source.empty_display_type = "IMAGE"
    source.data = bpy.data.images.new(name, width=size, height=size, alpha=True)
    source.empty_display_size = 2.0
    bpy.context.collection.objects.link(source)
    return source


def surface_data():
    y, x = np.indices((8, 8), dtype=np.float32)
    points = np.stack(((x - 3.5) / 8, (y - 3.5) / 8, np.ones_like(x)), axis=-1)
    intrinsics = np.asarray(((8, 0, 3.5), (0, 8, 3.5), (0, 0, 1)), dtype=np.float32)
    return cutout_source("Surface"), points, np.ones_like(x, dtype=bool), intrinsics


def test_balloon_build_starts_from_the_unified_single_sheet():
    result = _create_cutout_shape(cutout_source("Balloon Sheet"), "SOLID", 0.1)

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


@pytest.mark.parametrize("mode", ("BALLOON", "SHELL"))
def test_depth_surface_object_evaluates(mode):
    source, points, valid, intrinsics = surface_data()
    depth_image = _depth_image(points, valid)

    result = _create_cutout_shape(
        source,
        "DEPTH_SOLID",
        0.25,
        depth_image=depth_image,
        intrinsics=intrinsics,
        mode=mode,
    )

    assert all(abs(vertex.co.y) < 1e-8 for vertex in result.data.vertices)
    assert cutout_shape.BALLOON_ATTRIBUTE_NAME in result.data.attributes
    modifier = result.modifiers[0]
    assert modifier.node_group.name == cutout_shape.CUTOUT_NODE_GROUP_NAMES["DEPTH_SOLID"]
    layer = _group_node(material_data.load_node_group(material_data.IMAGE_MATERIAL_NODE_GROUP_NAME), result.data.materials[0].node_tree)
    assert layer.inputs["Object Space"].default_value is False
    assert modifier_value(modifier, node.modifier_input_identifier(modifier.node_group, "Mode")) == (1 if mode == "SHELL" else 0)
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
    source, points, validity, intrinsics = surface_data()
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


@pytest.mark.parametrize("mode", ("BALLOON", "SHELL"))
def test_depth_symmetry_uses_metric_plane_inputs(mode):
    source = cutout_source("Depth Symmetry", 100)
    crop_bounds = (50, 20, 90, 80)
    local_bounds = crop_plane_bounds(image_empty_bounds(source), crop_bounds, (100, 100))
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
        mode=mode,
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

    assert value(modifier, "Mode") == (1 if mode == "SHELL" else 0)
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
    depth, valid = depth_geometry.camera_depth_values(image_data.image_rgba(depth_image))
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
    node.set_modifier_input(modifier, "Mode", 0 if mode == "SHELL" else 1)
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
    padded = create_material_color_image(source, rgba=rgba, compensation=color_compensation(bpy.context.scene))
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


def test_local_cutout_builds_from_blender_image_pixels_without_a_job(monkeypatch):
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

    monkeypatch.setattr(cutout_main, "configured_cutout_boundary_padding", lambda _: 0.0)
    with patch.object(
        image_data,
        "image_rgba",
        wraps=image_data.image_rgba,
    ) as read_rgba:
        rgba = image_data.image_rgba(image)
        selection_mask = cutout_geometry.cutout_selection_mask(rgba, selection_path, alpha_threshold=0.5)
        target = cutout_main.CutoutTarget.bind(bpy.context, source)
        cutout_main.create_cutout_shape(
            target,
            cutout_main.CutoutSource.capture(source, selection_mask.bounds, rgba, target.compensation),
            "FLAT",
            0.1,
            selection_mask,
            alpha_threshold=0.5,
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
    assert "sharp_face" not in result.data.attributes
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


@pytest.fixture
def api_source():
    source = cutout_source("Cutout API")
    source.data.pixels.foreach_set(np.ones(64 * 64 * 4, dtype=np.float32))
    bpy.utils.register_class(anyimage.Settings)
    bpy.types.Scene.anyimage_settings = bpy.props.PointerProperty(type=anyimage.Settings)
    bpy.utils.register_class(anyimage.Cutout)
    try:
        yield source
    finally:
        anyimage.runtime.disable()
        bpy.utils.unregister_class(anyimage.Cutout)
        del bpy.types.Scene.anyimage_settings
        bpy.utils.unregister_class(anyimage.Settings)


def test_cutout_api_defaults_to_full_frame_flat_with_alpha(api_source):
    pixels = np.ones((64, 64, 4), dtype=np.float32)
    pixels[:20, :, 3] = 0
    api_source.data.pixels.foreach_set(pixels.ravel())
    obj = anyimage.cutout(api_source).wait()
    corners = [(0, 0), (64, 0), (64, 64), (0, 64)]
    explicit = anyimage.cutout(api_source, corners, shape="FLAT").wait()
    assert obj.data.unit_test_compare(mesh=explicit.data) == "Same"
    np.testing.assert_allclose(obj.matrix_world, explicit.matrix_world)
    np.testing.assert_allclose(_evaluated_positions(obj), _evaluated_positions(explicit))


def test_cutout_uses_pending_empty_transform(api_source):
    first = anyimage.cutout(api_source).wait()
    api_source.location = (4, 5, 6)
    obj = anyimage.cutout(api_source).wait()
    np.testing.assert_allclose(obj.location, (4, 5, 6), atol=1e-5)
    assert bpy.context.object == first and first.select_get() and not obj.select_get()


@pytest.mark.parametrize("edition", ["full", "lite"])
def test_queued_cutout_uses_original_placement_and_settings_but_latest_image(api_source, edition):
    from anyimage.features.cutout import operators

    scene = bpy.context.scene
    scene.frame_set(17)
    scene.anyimage_settings.cutout_alpha_threshold = .3
    collection = bpy.data.collections.new("Destination")
    scene.collection.children.link(collection)
    bpy.context.view_layer.active_layer_collection = bpy.context.view_layer.layer_collection.children[collection.name]
    api_source.location = (1, 2, 3)
    replacement = bpy.data.images.new("Edited", 64, 64, alpha=True)
    replacement.pixels.foreach_set(np.full(64 * 64 * 4, .5, dtype=np.float32))

    def edit():
        yield
        api_source.data = replacement

    anyimage.runtime.submit(edit())
    cutout = anyimage.cutout if edition == "full" else operators.cutout
    job = cutout(api_source)
    assert job.state == "queued"
    scene.frame_set(2)
    scene.anyimage_settings.cutout_alpha_threshold = .9
    api_source.location = (10, 20, 30)
    other = bpy.data.scenes.new("Other")
    bpy.context.window.scene = other
    with patch.object(operators, "current_frame", wraps=operators.current_frame) as read:
        obj = job.wait()
    read.assert_called_once_with(api_source, 17)
    assert obj.users_collection == (collection,)
    assert obj.active_material.name == replacement.name
    np.testing.assert_allclose(obj.location, (1, 2, 3), atol=1e-5)
    assert bpy.context.scene == other and bpy.context.object is None


def test_queued_cutout_rejects_collection_moved_to_another_scene(api_source):
    scene = bpy.context.scene
    collection = bpy.data.collections.new("Destination")
    scene.collection.children.link(collection)
    bpy.context.view_layer.active_layer_collection = bpy.context.view_layer.layer_collection.children[collection.name]
    other = bpy.data.scenes.new("Other")

    def move_collection():
        yield
        scene.collection.children.unlink(collection)
        other.collection.children.link(collection)

    anyimage.runtime.submit(move_collection())
    job = anyimage.cutout(api_source)
    bpy.context.window.scene = other
    with pytest.raises(RuntimeError, match="cutout collection is no longer available"):
        job.wait()
    assert not collection.objects


@pytest.mark.parametrize("gesture,mode", [("LASSO", "BALLOON"), ("POLYLINE", "SHELL")])
def test_cutout_api_matches_operator_without_changing_tool(api_source, gesture, mode):
    settings = bpy.context.scene.anyimage_settings
    settings.cutout_gesture = "LASSO" if gesture == "POLYLINE" else "POLYLINE"
    settings.cutout_alpha_threshold = .4
    settings.cutout_edge_length = .06
    settings.cutout_fine_outline = True
    points = [(4, 3), (51, 4), (44, 27), (10, 25)]
    completed = []
    job = anyimage.cutout(api_source, points, shape="SOLID", mode=mode, on_done=completed.append)
    obj = job.wait()
    assert completed == [job] and obj is job.result and obj.type == "MESH"
    assert settings.cutout_gesture != gesture
    assert bpy.ops.anyimage.cutout(
        source_object_name=api_source.name, selection_path_json=SelectionPath(points).to_json(),
        shape="SOLID", gesture=gesture, edge_length=settings.cutout_edge_length,
        alpha_threshold=settings.cutout_alpha_threshold, fine_outline=settings.cutout_fine_outline,
    ) == {"FINISHED"}
    manual = bpy.context.object
    assert obj != manual and obj.data.unit_test_compare(mesh=manual.data) == "Same"
    np.testing.assert_allclose(obj.matrix_world, manual.matrix_world)
    np.testing.assert_allclose(_evaluated_positions(obj), _evaluated_positions(manual))
    modifier = obj.modifiers[0]
    assert modifier_value(modifier, node.modifier_input_identifier(modifier.node_group, "Mode")) == (mode == "SHELL")
    if mode == "SHELL":
        thickness = node.modifier_input_identifier(modifier.node_group, "Thickness", subtype="DISTANCE")
        assert modifier_value(modifier, thickness) == .5


def test_cutout_model_follows_preferences_and_tracks_installed_models(api_source, monkeypatch):
    from types import SimpleNamespace
    from anyimage import ai_preferences, ai_ui

    fast, base, pro = "MOGE2_VITS_NORMAL", "MOGE2_VITB_NORMAL", "MOGE3_VITL"
    prefs = SimpleNamespace(geometry_model=base)
    installed = {base, pro}
    monkeypatch.setattr(ai_preferences, "addon_preferences", lambda: prefs)
    monkeypatch.setattr(ai_ui, "model_available", installed.__contains__)
    settings = bpy.context.scene.anyimage_settings
    assert [item[1] for item in ai_ui.cutout_model_items(settings, None)] == ["Base", "Pro"]
    assert settings.cutout_model == base
    prefs.geometry_model = pro
    assert settings.cutout_model == pro
    with pytest.raises(TypeError):
        settings.cutout_model = fast
    settings.cutout_model = base
    installed.add(fast)
    assert settings.cutout_model == base and prefs.geometry_model == pro
    settings.cutout_model = pro
    prefs.geometry_model = fast
    assert settings.cutout_model == fast
    prefs.geometry_model = pro
    settings.cutout_model = base
    installed.remove(base)
    assert settings.cutout_model == pro
    installed.remove(pro)
    assert settings.cutout_model == fast
    installed.clear()
    assert settings.cutout_model == "NONE"
    assert ai_preferences.cutout_model(bpy.context) == pro


def test_local_cutout_skips_model_lookup(api_source, monkeypatch):
    from anyimage import ai_ui

    lookup = Mock(return_value=False)
    monkeypatch.setattr(ai_ui, "model_available", lookup)
    assert anyimage.cutout(api_source).wait().type == "MESH"
    bpy.context.scene.anyimage_settings.cutout_generate_normal = True
    assert anyimage.cutout(api_source, shape="SOLID", generate_normal=False).wait().type == "MESH"
    lookup.assert_not_called()


def test_missing_cutout_model_keeps_local_shapes_and_rejects_explicit_depth(api_source, monkeypatch):
    from anyimage import ai_ui
    from anyimage.common import ai

    monkeypatch.setattr(anyimage.runtime, "is_ready", lambda: True)
    monkeypatch.setattr(ai_ui, "model_available", lambda key: False)
    monkeypatch.setattr(ai, "model_available", lambda key: False)
    bpy.context.scene.anyimage_settings.cutout_generate_normal = True
    with patch.object(anyimage.runtime, "call") as request:
        assert anyimage.cutout(api_source).wait().type == "MESH"
        for shape in ("SOLID", "DEPTH_SOLID"):
            with pytest.raises(RuntimeError, match="Preferences > Add-ons > Any Image > AI"):
                anyimage.cutout(api_source, shape=shape, model="MOGE3_VITL").wait()
        request.assert_not_called()


@pytest.mark.parametrize("shape,model,generate_normal", [
    ("FLAT", None, True),
    ("SOLID", None, None),
    ("SOLID", "MOGE2_VITB_NORMAL", None),
    ("DEPTH_SOLID", None, False),
    ("DEPTH_SYMMETRY", "MOGE2_VITB_NORMAL", None),
])
def test_cutout_api_uses_current_settings_and_keeps_one_job(api_source, shape, model, generate_normal, monkeypatch):
    from anyimage import ai_ui
    from anyimage.common import ai
    from anyimage.features.cutout import ai_operators

    settings = bpy.context.scene.anyimage_settings
    settings.cutout_generate_normal = shape == "SOLID"
    runtime = anyimage.runtime
    obj = object()
    monkeypatch.setattr(runtime, "is_ready", lambda: True)
    monkeypatch.setattr(ai_ui, "model_available", lambda key: True)
    monkeypatch.setattr(ai, "model_available", lambda key: True)
    settings.cutout_model = "MOGE3_VITL"

    def predict(name, parameters):
        assert name == "generate_cutout_artifacts"
        assert parameters["model"] == (model or "MOGE3_VITL")
        assert ("refine_steps" in parameters) == (model is None)
        assert parameters["generate_depth"] == (shape in {"DEPTH_SOLID", "DEPTH_SYMMETRY"})
        yield .5, "Processing"
        return Mock(value={"intrinsics": "Camera"})

    monkeypatch.setattr(runtime, "call", predict)
    with (
        patch.object(ai_operators, "load_geometry_image"),
        patch.object(ai_operators, "create_cutout_shape", return_value=obj) as create,
    ):
        job = anyimage.cutout(api_source, [(4, 8), (35, 8), (32, 46)], shape=shape,
                              mode="SHELL", edge_length=.03, alpha_threshold=0, model=model, generate_normal=generate_normal)
        assert runtime.jobs == [job] and job.result is None
        settings.cutout_fine_outline = True
        assert job.wait() is obj and not runtime.jobs
    assert settings.cutout_model == "MOGE3_VITL"
    assert ai.geometry_job_parameters(bpy.context)["model"] == "MOGE2_VITS_NORMAL"
    assert create.call_args.args[2:4] == (shape, .03)
    assert create.call_args.kwargs["alpha_threshold"] == 0
    assert create.call_args.kwargs["mode"] == "SHELL"
    assert create.call_args.kwargs["fine_outline"] is False
    assert settings.cutout_edge_length == pytest.approx(.1)


def test_cutout_api_rejects_invalid_input_before_ai_or_scene_changes(api_source):
    points = [(2, 4), (50, 4), (35, 37)]
    with patch.object(anyimage.runtime, "call") as request:
        for options in ({"mode": "POLYLINE"}, {"alpha_threshold": 1.2}, {"edge_length": 0},
                        {"points": []}, {"points": points[:2]}, {"generate_normal": "False"},
                        {"model": "BEN2"}, {"model": "UNKNOWN"}):
            job = anyimage.cutout(api_source, shape="DEPTH_SOLID", **{"points": points, **options})
            assert job.done and job.state == "failed" and job.error and job.result is None
        request.assert_not_called()
    assert list(bpy.context.scene.objects) == [api_source]


@pytest.mark.parametrize("switch", ["none", "selection", "scene"])
def test_job_creates_cutout_after_source_is_deleted(tmp_path, monkeypatch, switch):
    from types import SimpleNamespace
    from anyimage.common.image_target import object_image_texture
    from anyimage.features.cutout import ai_operators
    from tests.support.image_texture import image_job_state, resume_job
    from PIL import Image

    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Crop source", 32, 32, alpha=True)
    image.pixels.foreach_set(np.tile(np.array([.5, .2, .1, 1], np.float32), 32 * 32))
    bpy.context.scene.view_settings.view_transform = "AgX"
    prefs = SimpleNamespace(color_compensation=.6)
    monkeypatch.setattr("anyimage.preferences.addon_preferences", lambda context=None: prefs)
    compensation = color_compensation(bpy.context.scene)
    expected = image_data.image_rgba(create_material_color_image(image, compensation=compensation))[0, 0]
    owner = bpy.data.objects.new("Cutout placement", None)
    owner.empty_display_type = "IMAGE"
    owner.data = image
    owner.location = (2, 3, 4)
    bpy.context.collection.objects.link(owner)
    destination = bpy.context.collection
    bpy.context.view_layer.update()
    path = SelectionPath(((4, 4), (28, 4), (28, 28), (4, 28)))
    op = image_job_state(ai_operators.CutoutAI,
                         source_object_name=owner.name, selection_path_json=path.to_json(),
                         shape="FLAT", model="MOGE2_VITS_NORMAL", edge_length=.1, alpha_threshold=.25, fine_outline=False,
                         boundary_padding=0, gesture="LASSO", report=lambda *_: None)
    monkeypatch.setattr(ai_operators, "geometry_job_parameters", lambda *args: {})
    monkeypatch.setattr(image_data, "pixel_digest", lambda _: pytest.fail("Cutout scanned the image for validation"))
    origin = next(area for area in bpy.context.screen.areas if area.type == "VIEW_3D")
    other = next(area for area in bpy.context.screen.areas if area.type == "PROPERTIES")
    other.type = "VIEW_3D"
    with bpy.context.temp_override(area=origin):
        op._window, op._area, op._region = bpy.context.window, origin, bpy.context.region
        queued_image = bpy.data.images.new("Transparent while queued", 32, 32, alpha=True)
        owner.data = queued_image
        op.bind(bpy.context)
        prefs.color_compensation = 0
        bpy.context.scene.view_settings.view_transform = "Standard"
        owner.data = image
        bpy.data.images.remove(queued_image)
        owner.location = (20, 30, 40)
        bpy.context.view_layer.update()
        steps = op.run()
        assert next(steps).name == "generate_cutout_artifacts"
    assert origin.spaces.active.shading.type == "SOLID"
    try:
        bpy.data.objects.remove(owner, do_unlink=True)
        bpy.data.images.remove(image)
        if switch == "scene":
            bpy.context.window.scene = bpy.data.scenes.new("Other")
        if switch != "none":
            selected = bpy.data.objects.new("Other", None)
            bpy.context.collection.objects.link(selected)
            bpy.context.view_layer.objects.active = selected
            selected.select_set(True)
        normal = tmp_path / "normal.png"
        Image.new("RGB", (24, 24), (128, 128, 255)).save(normal)
        bpy.ops.ed.undo_push(message="Source deleted")
        with bpy.context.temp_override(area=other):
            with op._step_context():
                list(resume_job(steps, SimpleNamespace(file=lambda _: normal)))
            assert other.spaces.active.shading.type == "SOLID"
            assert origin.spaces.active.shading.type == ("SOLID" if switch == "scene" else "MATERIAL")
        obj = bpy.data.objects["Cutout placement"]
        assert obj.users_collection == (destination,)
        if switch != "none":
            assert bpy.context.object == selected and selected.select_get() and not obj.select_get()
        else:
            assert bpy.context.object == obj
        assert obj.type == "MESH" and obj.active_material.name == "Crop source"
        np.testing.assert_array_equal(image_data.image_rgba(object_image_texture(obj).image)[12, 12], expected)
        np.testing.assert_allclose(obj.matrix_world.translation, (2, 3, 4), atol=.1)
        assert bpy.ops.ed.undo() == {"FINISHED"}
        assert "Cutout placement" not in bpy.data.objects
    finally:
        steps.close()
