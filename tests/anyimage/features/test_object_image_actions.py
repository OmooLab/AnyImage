from types import SimpleNamespace
from unittest.mock import Mock, patch

import bpy
import numpy as np
import pytest

import anyimage
from anyimage import ai_ui as menu
from anyimage.common import material as material_data
from anyimage.common.image_target import (
    ImageEditTarget,
    image_edit_owner,
    object_image_texture,
)
from anyimage.features import remove_bg, upscale
from anyimage.runtime import runtime
from tests.support.image_texture import assert_image_actions, commit_upscale, image_edit_undo
from tests.support.materials import shadeless_material


@pytest.fixture(autouse=True)
def clean_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _image_object(material, name="Image object"):
    mesh = bpy.data.meshes.new(name)
    mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    obj["o_image_object"] = True
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    return obj


def _context(obj):
    return SimpleNamespace(
        space_data=SimpleNamespace(type="VIEW_3D"),
        object=obj,
        scene=bpy.context.scene,
    )


def _material(kind="PLAIN"):
    color = bpy.data.images.new(f"{kind} Color", width=4, height=3, alpha=True)
    if kind == "SHADELESS":
        return shadeless_material(color), color
    if kind == "PANORAMA":
        return material_data.create_image_material(color, emission_strength=1.0), color
    return material_data.create_image_material(color), color


def test_pending_edits_follow_shared_material_replacement(tmp_path):
    material, image = _material()
    first_owner = _image_object(material, "First")
    second_owner = _image_object(material, "Second")
    first = ImageEditTarget.bind(_context(first_owner))
    second = ImageEditTarget.bind(_context(first_owner))
    commit_upscale(first, tmp_path)
    object_image_texture(second_owner).name = "Other object's texture"
    commit_upscale(second, tmp_path)
    assert first_owner.active_material != material
    assert second_owner.active_material == material
    assert object_image_texture(second_owner).image == image
    assert tuple(object_image_texture(first_owner).image.size) == (8, 6)


def test_pending_edits_follow_duplicated_texture_after_material_copy():
    material, image = _material()
    _image_object(material, "Other")
    obj = _image_object(material)
    tree = material.node_tree
    pending = ImageEditTarget.bind(_context(obj))
    original = pending.owner
    for node in tree.nodes:
        node.select = node == original
    tree.nodes.active = original
    area = next(area for area in bpy.context.screen.areas if area.type == "VIEW_3D")
    area.ui_type = "ShaderNodeTree"
    with bpy.context.temp_override(area=area):
        assert bpy.ops.node.duplicate() == {"FINISHED"}
    duplicate = tree.nodes.active
    assert duplicate != original
    assert ImageEditTarget.bind(_context(obj)).owner == pending.owner == original
    for link in list(tree.links):
        if link.from_node == original:
            tree.links.new(duplicate.outputs[link.from_socket.name], link.to_socket)

    first = ImageEditTarget.bind(_context(obj))
    second = ImageEditTarget.from_source(obj, bpy.context.scene)
    assert first.owner == second.owner == duplicate
    first_result = first.commit(bpy.data.images.new("First", width=8, height=6))
    assert second.image == first_result
    second.commit(bpy.data.images.new("Second", width=16, height=12))
    assert tuple(object_image_texture(obj).image.size) == (16, 12)
    assert obj.active_material.node_tree.nodes[original.name].image == image
    copied_tree = obj.active_material.node_tree
    copied_tree.nodes.remove(copied_tree.nodes[duplicate.name])
    with pytest.raises(RuntimeError, match="no longer available"):
        _ = second.image


@pytest.mark.parametrize("kind", ["PLAIN", "PANORAMA", "SHADELESS"])
def test_marked_object_resolves_material_color(kind):
    material, color = _material(kind)
    obj = _image_object(material)

    node = object_image_texture(obj)
    assert node is not None and node.image == color
    assert image_edit_owner(_context(obj)) == node
    target = ImageEditTarget.bind(_context(obj))
    assert target.object_owner == obj
    assert target.material == material
    assert target.material_slot == 0
    assert target.image == color


def test_ordinary_object_uses_first_texture_of_current_material():
    material = bpy.data.materials.new("Unknown")
    material.use_nodes = True
    tree = material.node_tree
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = bpy.data.images.new("Unknown Color", width=4, height=3)
    tree.links.new(texture.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])
    other = tree.nodes.new("ShaderNodeTexImage")
    other.image = bpy.data.images.new("Other paint image", width=4, height=3)
    obj = _image_object(material)

    obj.data.materials.append(bpy.data.materials.new("Second"))
    obj.active_material_index = 1
    del obj["o_image_object"]
    context = _context(obj)
    assert not material.texture_paint_images
    assert image_edit_owner(context) is None
    obj.active_material_index = 0
    assert image_edit_owner(context) == texture
    assert not material.texture_paint_images
    target = ImageEditTarget.bind(context)
    assert target.owner == texture
    bpy.context.tool_settings.image_paint.mode = "MATERIAL"
    material.paint_active_slot = 1
    tree.nodes.active = other
    assert image_edit_owner(context) == texture

    tree.links.new(other.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Roughness"])
    texture.image.name = "Diffuse"
    assert image_edit_owner(context) == texture
    other.image.name = "albedo_COLOR.png"
    assert image_edit_owner(context) == other
    texture.image.name = "base_color"
    assert image_edit_owner(context) == texture


@pytest.mark.parametrize("edit", ["reroute", "disconnect", "remove_shader"])
def test_object_color_target_survives_shader_edits(edit):
    material, color = _material()
    obj = _image_object(material)
    target = ImageEditTarget.bind(_context(obj))
    tree = material.node_tree
    shader = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    if edit == "reroute":
        source = shader.inputs["Base Color"].links[0].from_socket
        reroute = tree.nodes.new("NodeReroute")
        tree.links.new(source, reroute.inputs[0])
        tree.links.new(reroute.outputs[0], shader.inputs["Base Color"])
    elif edit == "disconnect":
        tree.links.clear()
    else:
        tree.nodes.remove(shader)
    assert target.image == color


def test_object_target_rejects_changed_material_slot():
    material, _color = _material()
    obj = _image_object(material)
    target = ImageEditTarget.bind(_context(obj))
    replacement, _replacement_color = _material("PANORAMA")
    obj.material_slots[0].material = replacement

    with pytest.raises(RuntimeError, match="no longer available"):
        _ = target.image


@pytest.mark.parametrize("sharing", ["material", "image"])
def test_object_commit_isolates_shared_data(sharing):
    material, source = _material()
    obj = _image_object(material)
    if sharing == "material":
        other = obj.copy()
    else:
        other = bpy.data.objects.new("Other", None)
        other.empty_display_type = "IMAGE"
        other.data = source
    bpy.context.collection.objects.link(other)
    target = ImageEditTarget.bind(_context(obj))
    result = bpy.data.images.new("Result", width=8, height=6, alpha=True)
    result.pixels.foreach_set(np.tile((0.8, 0.4, 0.2, 0.5), 48).astype(np.float32))
    committed = target.commit(result)
    assert object_image_texture(obj).image == committed != source
    assert tuple(committed.size) == (8, 6)
    assert tuple(source.size) == (4, 3)
    if sharing == "material":
        assert obj.active_material != material == other.active_material
        assert object_image_texture(other).image == source
    else:
        assert other.data == source


@pytest.mark.parametrize("operation", [upscale.Upscale, remove_bg.RemoveBg])
def test_object_action_undo_redo_restores_shared_material(tmp_path, operation):
    material, source = _material()
    first = _image_object(material, "First")
    _image_object(material, "Second")
    source_pixels = source.pixels[:]

    def assert_isolated(size):
        edited = bpy.data.objects["First"]
        other = bpy.data.objects["Second"]
        assert edited.active_material != other.active_material
        assert tuple(object_image_texture(edited).image.size) == size
        assert tuple(object_image_texture(other).image.size) == (4, 3)

    with image_edit_undo(operation, _context(first), tmp_path) as size:
        assert_isolated(size)
        assert bpy.ops.ed.undo() == {"FINISHED"}
        restored = bpy.data.objects["First"]
        assert restored.active_material == bpy.data.objects["Second"].active_material
        np.testing.assert_array_equal(object_image_texture(restored).image.pixels[:], source_pixels)
        assert bpy.ops.ed.redo() == {"FINISHED"}
        assert_isolated(size)


def test_object_menu_and_operator_polls_use_marked_object():
    material, _color = _material()
    obj = _image_object(material)
    context = _context(obj)
    layout = Mock()

    anyimage.draw_image_object_context_menu(SimpleNamespace(layout=layout), context)
    layout.menu.assert_called_once_with(menu.ObjectMenu.bl_idname, icon="OUTLINER_OB_IMAGE")
    layout.menu.reset_mock()
    obj["o_image_object"] = False
    anyimage.draw_image_object_context_menu(SimpleNamespace(layout=layout), context)
    layout.menu.assert_called_once_with(menu.TextureNodeMenu.bl_idname, icon="OUTLINER_OB_IMAGE")
    obj["o_image_object"] = True

    assert_image_actions(menu.ObjectMenu, context, bake=True)
    with patch.object(runtime, "state", return_value="IDLE"), patch.object(
        upscale,
        "configured_max_ai_input_size",
        return_value=2048,
    ):
        assert remove_bg.RemoveBg.poll(context)
        assert upscale.Upscale.poll(context)
