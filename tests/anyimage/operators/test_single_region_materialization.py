"""Verify static conversion of Plane, Depth Plane, Relief Plane and Panorama."""

import bpy
import numpy as np
import pytest
from unittest.mock import Mock
from types import SimpleNamespace

from anyimage.common.image import image_pixels
from anyimage.common.material import create_image_material
from anyimage.common.node import set_modifier_input
from anyimage.operators.bake_mesh import BakeMesh
from anyimage.operators.bake_mesh.geometry import PROTOCOL_ATTRIBUTES, mesh_bake_modifiers
from anyimage.operators.bake_mesh import materials
from nodes.O_AnyImage.O_AnyImage.shader.o_texture_to_layer import OTextureToLayer
from tests.support.planes import create_surface
from tests.support.panorama import panorama
from tests.support.mesh_bake import add_post_bake_modifiers, mesh_geometry, modifier_inputs, render_material
from tests.support.materials import shadeless_material


@pytest.fixture(params=["PLANE", "DEPTH", "RELIEF", "PANORAMA"])
def image_object(request):
    kind = request.param
    if kind == "PANORAMA":
        obj, set_value = panorama(subdivide=1)
        set_value("Horizon Bend", -0.1)
        obj.data.from_pydata([(0, 0, 0)], [], [], shade_flat=False)
    else:
        obj, set_value, plane, *_ = create_surface("DEPTH" if kind == "PLANE" else kind)
        if kind == "PLANE":
            obj.modifiers[0].node_group = plane
        else:
            set_value("Depth Scale", .5)
            set_value("Subdivide", 4)
    OTextureToLayer.create_group()
    color = bpy.data.images.new("Color", width=128, height=64, alpha=True, float_buffer=True)
    color.colorspace_settings.name = "Non-Color"
    color.pixels.foreach_set(np.linspace(0, 1, 128 * 64 * 4, dtype=np.float32))
    normal = None
    if kind in {"DEPTH", "RELIEF"}:
        normal = bpy.data.images.new("Normal", width=128, height=64, alpha=True, float_buffer=True)
        normal.colorspace_settings.name = "Non-Color"
        normal.pixels.foreach_set(np.tile(np.array([.7, .6, .95, 1], np.float32), 128 * 64))
        normal.pack()
    if kind == "PANORAMA":
        material = create_image_material(color, texture_extension="REPEAT", emission_strength=1.0)
    else:
        material = create_image_material(color, normal_image=normal,
                                         normal_space="OBJECT" if kind == "DEPTH" else "TANGENT")
    obj.data.materials.clear()
    obj.data.materials.append(material)
    obj["o_image_object"] = True
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    obj.update_tag(refresh={"DATA"})
    bpy.context.view_layer.update()
    yield obj, kind, color, normal
    bpy.ops.wm.read_factory_settings(use_empty=True)


def test_four_conversions_keep_single_uv_and_existing_images(image_object, monkeypatch):
    obj, kind, color, normal = image_object
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    positions = np.array([v.co[:] for v in evaluated.vertices])
    uv = np.array([v.uv[:] for v in evaluated.uv_layers["UVMap"].data])
    faces = [tuple(p.vertices) for p in evaluated.polygons]
    trailing = add_post_bake_modifiers(obj)
    states = [(m.show_viewport, m.show_render) for m in trailing]
    final_positions, final_faces = mesh_geometry(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data)
    group = trailing[1].node_group
    node_inputs = modifier_inputs(trailing[1])
    animation = obj.animation_data.action
    drivers = [(d.data_path, d.driver.expression) for d in obj.animation_data.drivers]
    material = obj.active_material
    images = {i.name: i.as_pointer() for i in bpy.data.images}
    expected_color = image_pixels(color).copy()
    bake = Mock(wraps=materials.bake_tangent_normal)
    monkeypatch.setattr(materials, "bake_tangent_normal", bake)
    assert BakeMesh.poll(bpy.context)
    operator = SimpleNamespace(report=Mock())
    assert BakeMesh.execute(operator, bpy.context) == {"FINISHED"}
    assert tuple(obj.modifiers) == trailing and not BakeMesh.poll(bpy.context)
    assert [(m.show_viewport, m.show_render) for m in trailing] == states
    assert trailing[1].node_group == group and modifier_inputs(trailing[1]) == node_inputs
    assert obj.animation_data.action == animation
    assert [(d.data_path, d.driver.expression) for d in obj.animation_data.drivers] == drivers
    assert "o_image_object" not in obj
    assert obj.active_material == material
    remaining = {i.name: i.as_pointer() for i in bpy.data.images}
    assert all(images[name] == identity for name, identity in remaining.items() if name in images)
    assert not set(remaining) - set(images)
    assert set(images) - set(remaining) == ({"Radial Depth"} if kind == "PANORAMA" else {"Camera"} if kind != "PLANE" else set())
    np.testing.assert_array_equal(image_pixels(color), expected_color)
    np.testing.assert_array_equal([v.co[:] for v in obj.data.vertices], positions)
    np.testing.assert_array_equal([v.uv[:] for v in obj.data.uv_layers["UVMap"].data], uv)
    assert [tuple(p.vertices) for p in obj.data.polygons] == faces
    actual_positions, actual_faces = mesh_geometry(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data)
    np.testing.assert_allclose(actual_positions, final_positions, atol=1e-6)
    assert actual_faces == final_faces
    assert not set(obj.data.attributes.keys()) & PROTOCOL_ATTRIBUTES
    assert list(obj.data.uv_layers.keys()) == ["UVMap"]
    assert "sharp_face" not in obj.data.attributes
    assert bake.call_count == int(kind in {"DEPTH", "RELIEF"})
    if normal is not None:
        assert tuple(normal.size) == (128, 64)
        layer = next(n for n in material.node_tree.nodes if n.type == "GROUP")
        assert not layer.inputs["Object Space"].default_value
    if kind == "RELIEF":
        # The uniform source normal should fade to a flat tangent normal at the rim.
        pixels = image_pixels(normal).reshape(64, 128, 4)
        np.testing.assert_allclose(pixels[32, 0, :3], (.5, .5, 1), atol=.02)
        np.testing.assert_allclose(pixels[32, 64, :3], (.6, .55, .987), atol=.01)
        assert "o_normal_reduction" not in obj.data.attributes
    bpy.context.scene.frame_set(2)
    assert trailing[0].strength == pytest.approx(.6)


@pytest.mark.parametrize("image_object", ["PLANE"], indirect=True)
@pytest.mark.parametrize("animation", ["keyframe", "driver"])
def test_visibility_animation_does_not_apply_subsequent_modifier_twice(image_object, animation):
    obj, *_ = image_object
    expected, faces = mesh_geometry(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data)
    trailing = add_post_bake_modifiers(obj)
    if animation == "driver":
        visibility = trailing[0].driver_add("show_viewport")
        visibility.driver.expression = "True"
    else:
        trailing[0].keyframe_insert(data_path="show_viewport", frame=1)
    bpy.context.view_layer.update()
    assert BakeMesh.execute(SimpleNamespace(report=Mock()), bpy.context) == {"FINISHED"}
    np.testing.assert_array_equal(mesh_geometry(obj.data)[0], expected)
    assert mesh_geometry(obj.data)[1] == faces
    assert trailing[0].show_viewport
    if animation == "driver":
        assert not visibility.mute


@pytest.mark.parametrize("image_object,depth_scale", [
    ("DEPTH", 0), ("DEPTH", 1.5), ("RELIEF", .5), ("PANORAMA", 1),
], indirect=["image_object"])
def test_single_region_normal_render_survives_attribute_cleanup(image_object, tmp_path, depth_scale):
    obj, kind, _, normal = image_object
    from scipy.ndimage import binary_erosion

    modifier = obj.modifiers[0]
    set_modifier_input(modifier, "Depth Scale", depth_scale)
    obj.update_tag(refresh={"DATA"})
    bpy.context.view_layer.update()
    layer = next(n for n in obj.active_material.node_tree.nodes if n.type == "GROUP")
    strength = .6 if kind == "RELIEF" else 1.0
    layer.inputs["Normal Scale"].default_value = strength
    direction = (0, -.2, 0) if kind == "PANORAMA" else (0, -1, 0)
    before = render_material(obj, tmp_path / "before.exr", direction, with_uv_coverage=True)
    obj.data = materials.materialize_mesh_and_textures(bpy.context, obj, mesh_bake_modifiers(obj))
    obj.modifiers.clear()
    after = render_material(obj, tmp_path / "after.exr", direction, with_uv_coverage=True)
    np.testing.assert_array_equal(before[1], after[1])
    visible = binary_erosion(before[1] == 1, iterations=3)
    source_normals = before[0][visible, :3] * 2 - 1
    np.testing.assert_allclose(np.linalg.norm(source_normals, axis=-1), 1, atol=.01)
    errors = np.linalg.norm(before[0][visible, :3] - after[0][visible, :3], axis=-1)
    assert len(errors) and np.quantile(errors, .95) < .04, (kind, np.quantile(errors, [.5, .95, 1]))
    assert layer.inputs["Normal Scale"].default_value == pytest.approx(strength)
    assert not set(obj.data.attributes.keys()) & PROTOCOL_ATTRIBUTES


@pytest.mark.parametrize("image_object", ["DEPTH", "PANORAMA"], indirect=True)
def test_single_region_undo_redo(image_object):
    obj, kind, color, normal = image_object
    name = obj.name
    source_mesh_name = obj.data.name
    image_names = [i.name for i in (color, normal) if i is not None]
    original_pixels = {name: image_pixels(bpy.data.images[name]).copy() for name in image_names}
    depth_name = "Radial Depth" if kind == "PANORAMA" else "Camera" if kind != "PLANE" else None
    if depth_name:
        bpy.data.images[depth_name].pack()
    trailing = add_post_bake_modifiers(obj)
    names = [m.name for m in trailing]
    bpy.context.preferences.edit.use_global_undo = True
    bpy.utils.register_class(BakeMesh)
    try:
        bpy.ops.ed.undo_push(message="Before conversion")
        assert bpy.ops.anyimage.bake_mesh("EXEC_DEFAULT", True) == {"FINISHED"}
        assert source_mesh_name not in bpy.data.meshes
        assert "o_image_object" not in bpy.data.objects[name]
        converted_pixels = {name: image_pixels(bpy.data.images[name]).copy() for name in image_names}
        assert bpy.ops.ed.undo() == {"FINISHED"}
        assert bpy.data.objects[name].data.name == source_mesh_name
        assert any(n.type == "GROUP" and n.node_tree.name == "O Texture to Layer"
                   for n in bpy.data.objects[name].active_material.node_tree.nodes)
        assert len(bpy.data.objects[name].modifiers) == len(names) + 1
        assert bpy.data.objects[name]["o_image_object"] is True
        if depth_name:
            assert depth_name in bpy.data.images
        for image_name in image_names:
            np.testing.assert_array_equal(image_pixels(bpy.data.images[image_name]), original_pixels[image_name])
        assert bpy.ops.ed.redo() == {"FINISHED"}
        assert source_mesh_name not in bpy.data.meshes
        assert any(n.type == "GROUP" for n in bpy.data.objects[name].active_material.node_tree.nodes)
        assert [m.name for m in bpy.data.objects[name].modifiers] == names
        assert "o_image_object" not in bpy.data.objects[name]
        if depth_name:
            assert depth_name not in bpy.data.images
        for image_name in image_names:
            np.testing.assert_array_equal(image_pixels(bpy.data.images[image_name]), converted_pixels[image_name])
    finally:
        bpy.utils.unregister_class(BakeMesh)


@pytest.mark.parametrize("image_object,user", [
    ("DEPTH", "none"), ("RELIEF", "modifier"),
    ("PANORAMA", "material"), ("PANORAMA", "unused_material"), ("DEPTH", "fake"),
], indirect=["image_object"])
def test_conversion_only_removes_unreferenced_depth(image_object, user, tmp_path):
    obj, kind, *_ = image_object
    depth_name = "Radial Depth" if kind == "PANORAMA" else "Camera"
    depth = bpy.data.images[depth_name]
    path = tmp_path / "depth.exr"
    depth.filepath_raw = str(path)
    depth.file_format = "OPEN_EXR"
    depth.save()
    depth.pack()
    disk_content = path.read_bytes()
    unrelated = bpy.data.images.new("Unrelated orphan", width=1, height=1)
    if user == "modifier":
        other = obj.copy()
        bpy.context.collection.objects.link(other)
    elif user in {"material", "unused_material"}:
        tree = obj.active_material.node_tree
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.image = depth
        if user == "material":
            shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
            tree.links.new(texture.outputs["Color"], shader.inputs["Metallic"])
    elif user == "fake":
        depth.use_fake_user = True
    assert BakeMesh.execute(SimpleNamespace(report=Mock()), bpy.context) == {"FINISHED"}
    assert (depth_name in bpy.data.images) == (user != "none")
    if user == "modifier":
        assert other.data != obj.data and other.data.users == 1
    assert unrelated.name in bpy.data.images
    assert path.read_bytes() == disk_content


@pytest.mark.parametrize("image_object", ["DEPTH"], indirect=True)
def test_conversion_failure_keeps_depth(image_object, monkeypatch):
    from anyimage.operators.bake_mesh import operators

    obj, kind, *_ = image_object
    depth = bpy.data.images["Radial Depth" if kind == "PANORAMA" else "Camera"]
    source = obj.data
    identity = depth.as_pointer()
    monkeypatch.setattr(operators, "materialize_mesh_and_textures", Mock(side_effect=RuntimeError("Injected failure")))
    operator = SimpleNamespace(report=Mock())
    assert BakeMesh.execute(operator, bpy.context) == {"CANCELLED"}
    operator.report.assert_called_once_with({"ERROR"}, "Injected failure")
    assert obj["o_image_object"] is True
    assert depth.as_pointer() == identity and depth.users > 0
    assert obj.data == source and len(obj.modifiers) == 1


@pytest.mark.parametrize("image_object", ["PLANE"], indirect=True)
@pytest.mark.parametrize("animated", [False, True])
def test_bake_existing_shadeless_material(image_object, animated):
    obj, _kind, color, _normal = image_object
    obj.data.materials[0] = shadeless_material(color)
    node = next(n for n in obj.active_material.node_tree.nodes if n.type == "TEX_IMAGE")
    operator = SimpleNamespace(report=Mock())
    if not animated:
        assert BakeMesh.execute(operator, bpy.context) == {"FINISHED"}
        assert not obj.modifiers
        output = obj.active_material.node_tree.get_output_node("CYCLES")
        group = output.inputs["Surface"].links[0].from_node
        assert group.node_tree.name == "O Shadeless"
        assert group.inputs["Color"].links[0].from_node == node
        assert tuple(node.image.size) == tuple(color.size) and node.image.packed_file
        return
    color.source = "SEQUENCE"
    node.interpolation = "Closest"
    node.extension = "CLIP"
    node.projection = "BOX"
    before = tuple(color.size)
    original_mesh = obj.data
    assert BakeMesh.execute(operator, bpy.context) == {"CANCELLED"}
    assert node.image == color and tuple(color.size) == before
    assert color.source == "SEQUENCE"
    assert (node.interpolation, node.extension, node.projection) == ("Closest", "CLIP", "BOX")
    assert obj.data == original_mesh and obj["o_image_object"]
    operator.report.assert_called_once()



@pytest.mark.parametrize("image_object", ["PLANE"], indirect=True)
def test_baked_color_texture_supports_object_and_node_actions(image_object):
    import anyimage
    from anyimage import ai_ui as menu
    from anyimage.common.image_target import active_texture_node, image_edit_owner
    from anyimage.operators.color_match import MatchColorReference
    from anyimage.operators.remove_background import RemoveImageBackground
    from anyimage.operators.upscale import UpscaleImage
    from anyimage.runtime import runtime
    from unittest.mock import patch

    obj, _kind, _color, _normal = image_object
    assert BakeMesh.execute(SimpleNamespace(report=Mock()), bpy.context) == {"FINISHED"}
    context = SimpleNamespace(object=obj, space_data=SimpleNamespace(type="VIEW_3D"), scene=bpy.context.scene)
    assert image_edit_owner(context).image.name == "Color"
    layout = Mock()
    anyimage.draw_image_object_context_menu(SimpleNamespace(layout=layout), context)
    layout.menu.assert_called_once_with(menu.TextureNodeMenu.bl_idname, icon="OUTLINER_OB_IMAGE")
    layout.reset_mock()
    with patch.object(runtime, "state", return_value="IDLE"):
        assert RemoveImageBackground.poll(context)
        assert not UpscaleImage.poll(context)
        assert not MatchColorReference.poll(context)
    material = obj.active_material
    node = next(n for n in material.node_tree.nodes if n.type == "TEX_IMAGE" and n.image.name == "Color")
    material.node_tree.nodes.active = node
    context.space_data = SimpleNamespace(type="NODE_EDITOR", tree_type="ShaderNodeTree", shader_type="OBJECT", id=material, edit_tree=material.node_tree)
    assert active_texture_node(context) == node
    with patch.object(menu, "draw_image_actions") as actions:
        anyimage.draw_texture_node_context_menu(SimpleNamespace(layout=layout), context)
    layout.menu.assert_called_once_with(menu.TextureNodeMenu.bl_idname, icon="OUTLINER_OB_IMAGE")


@pytest.mark.parametrize("image_object", ["PLANE"], indirect=True)
def test_bake_current_sequence_frame(image_object, tmp_path):
    from PIL import Image
    from anyimage.common.image import image_rgba, set_playback

    obj, _, color, _normal = image_object
    obj.data.materials[0] = shadeless_material(color)
    node = next(n for n in obj.active_material.node_tree.nodes if n.type == "TEX_IMAGE")
    for number in (1, 2):
        Image.new("RGBA", (8, 4), (number * 60, 20, 40, 255)).save(tmp_path / f"bake.{number:04}.png")
    node.image = bpy.data.images.load(str(tmp_path / "bake.0001.png"))
    node.image.source = "SEQUENCE"
    set_playback(node, (8, 0, 2, True))
    bpy.context.scene.frame_set(9)
    op = SimpleNamespace(report=Mock())
    assert BakeMesh.execute(op, bpy.context) == {"FINISHED"}, op.report.call_args
    assert node.image.source != "SEQUENCE" and node.image.packed_file
    assert round(image_rgba(node.image)[0, 0, 0] * 255) == 120
