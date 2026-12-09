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
from anyimage.operators import remove_background, upscale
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
    first, _ = ImageEditTarget.capture(_context(first_owner))
    second, _ = ImageEditTarget.capture(_context(first_owner))
    commit_upscale(first, tmp_path)
    commit_upscale(second, tmp_path)
    assert first_owner.active_material != material
    assert second_owner.active_material == material
    assert object_image_texture(second_owner).image == image
    assert tuple(object_image_texture(first_owner).image.size) == (8, 6)


@pytest.mark.parametrize("kind", ["PLAIN", "PANORAMA", "SHADELESS"])
def test_marked_object_resolves_material_color(kind):
    material, color = _material(kind)
    obj = _image_object(material)

    node = object_image_texture(obj)
    assert node is not None and node.image == color
    assert image_edit_owner(_context(obj)) == node
    target, _ = ImageEditTarget.capture(_context(obj))
    assert target.object_owner == obj
    assert target.material == material
    assert target.material_slot == 0
    target.validate_binding()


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
    target, _ = ImageEditTarget.capture(context)
    target.validate_binding()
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
    target, _ = ImageEditTarget.capture(_context(obj))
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
    if edit == "reroute":
        assert object_image_texture(obj).image == color
        target.validate_binding()
    else:
        assert object_image_texture(obj) is None
        with pytest.raises(RuntimeError):
            target.validate_binding()


def test_object_target_rejects_changed_material_slot():
    material, _color = _material()
    obj = _image_object(material)
    target, _ = ImageEditTarget.capture(_context(obj))
    replacement, _replacement_color = _material("PANORAMA")
    obj.material_slots[0].material = replacement

    with pytest.raises(RuntimeError, match="no longer available"):
        target.validate_binding()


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
    target, _ = ImageEditTarget.capture(_context(obj))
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


@pytest.mark.parametrize("operation", [upscale.UpscaleImage, remove_background.RemoveImageBackground])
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
        assert remove_background.RemoveImageBackground.poll(context)
        assert upscale.UpscaleImage.poll(context)
